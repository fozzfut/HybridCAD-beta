# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Part and assembly drawings (GOST Р 2.109-2023) from fc_export.py data."""
import math, re
import numpy as np
from .eskd_pdf import Doc, Sheet, S, S2, SCALES, scale_text, num, FORMATS, STD_SIZES, shelf_base, ink_below
from .eskd_pdf import hatch_material_of, seg_hits_box, boxes_overlap, box_seg_dist, SegGrid, ImageBox, ContentRuleError
from .eskd_pdf import paper_of, frame_of, field_of, block_size, column_width
from ..standards import current as standard, say
from . import localcut as _lc

DRILL = {2.05: "M2,5", 2.5: "M3", 3.3: "M4", 4.2: "M5", 5.0: "M6", 6.8: "M8", 8.5: "M10", 10.2: "M12"}
CLEAR = {2.9: "M2,5", 3.4: "M3", 4.5: "M4", 5.5: "M5", 6.6: "M6", 9.0: "M8", 11.0: "M10"}
COARSE = {"M1,6": 0.35, "M2": 0.4, "M2,5": 0.45, "M3": 0.5, "M4": 0.7, "M5": 0.8, "M6": 1.0, "M8": 1.25,
          "M10": 1.5, "M12": 1.75, "M16": 2.0}

LETTERS = "АБВГДЕЖИКЛМНПРСТУФЦШЩЭЮЯ"
VIEW_NAME = {"main": "Главный вид", "below": "Вид сверху", "left": "Вид слева", "above": "Вид снизу",
             "right": "Вид справа", "rear": "Вид сзади"}

KIND_WORDS = {"boss": ("выступ", "выступа", "выступов"), "pocket": ("карман", "кармана", "карманов"),
              "through": ("окно", "окна", "окон"), "step": ("уступ", "уступа", "уступов"),
              "island": ("участок", "участка", "участков"), "cavity": ("полость", "полости", "полостей"),
              "outline": ("элемент", "элемента", "элементов")}


def count_words(n, kind):
    w = KIND_WORDS.get(kind, KIND_WORDS["outline"])
    k = n % 100
    return "%d %s" % (n, w[0] if (k % 10 == 1 and k != 11) else (w[1] if (2 <= k % 10 <= 4 and not 12 <= k <= 14) else w[2]))

TT_GROUPS = ["material", "joints", "dims", "gaps", "adjust", "quality", "tests", "surface", "marking",
             "transport", "operation", "abbrev", "refs_kd", "refs_other"]
_TT_KEYS = [
    ("refs_kd", r"электронн\w* модел|\bЭМД\b|\bЭСБ\b|\bЭМСЕ\b|ГОСТ Р? ?2\.052|\bИМ\b|сборочн\w* чертеж"),
    ("material", r"материал|заготовк|термообработ|твердост|изготовить|вырезать|заполнени\w|печат\w* \(FDM|лазерн\w* резк"),
    ("joints", r"затяж|момент\w* затяж|фиксатор|штифт|свар|пайк|клеит|заклеп"),
    ("adjust", r"регулир|настро|плавн|прогон"),
    ("gaps", r"зазор|выставить|расположени"),
    ("tests", r"испыта"),
    ("surface", r"покрыти|анодир|аквабласт|окраск|облой|поддержки удал|шероховат|грат|окалин|кромк\w* (после|притуп|зачист)|острые кромки"),
    ("marking", r"маркир|клейм"),
    ("transport", r"транспортир|хранени"),
    ("operation", r"эксплуатац"),
    ("abbrev", r"сокращени"),
    ("dims", r"размер|допуск(?!ает)|отклонени|плоскостност|параллельност|позиционн|резьб|радиус|кромк|гиб|масс"),
]
DASH_HIDDEN = [3.0, 1.5]

_N = r"\d+(?:,\d+)?"
_D = r"Ø" + _N + r"(?:[A-Za-z]{1,2}\d{1,2})?"
_Z = r"M" + _N + r"(?:×" + _N + r")?-\d[HG]"
GOST2318 = {
    "1": r"^%s(?:/%s×%s°)?$" % (_D, _N, _N),
    "2": r"^%s×%s(?:-%s×%s°)?$" % (_D, _N, _N, _N),
    "3": r"^%s/%s×%s$" % (_D, _D, _N),
    "4": r"^%s/%s×%s°$" % (_D, _D, _N),
    "5": r"^%s$" % _Z,
    "6": r"^%s×%s-%s(?:/%s×%s°)?$" % (_Z, _N, _N, _N, _N),
    "7": r"^%s×%s(?:/%s×%s°)?$" % (_Z, _N, _N, _N),
    "8": r"^%s/(?:%s×%s°|%s×%s°|%s×%s)$" % (_Z, _D, _N, _N, _N, _D, _N),
    "9": r"^%s/%s×%s×%s°$" % (_D, _D, _N, _N),
}
SEE_SECTION = "см. разрез"


def gost2318_type(txt):
    for k, rx in GOST2318.items():
        if re.match(rx, txt): return k
    return None


def _near(d, table, tol=0.02):
    for k, v in table.items():
        if abs(d - k) <= tol: return v
    return None


def dot(a, b): return sum(x * y for x, y in zip(a, b))


def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _pnum(s):
    t = str(s).replace("*", "").strip()
    m_ = re.match(r"^(?:\d+ фас\w+ )?(\d+(?:,\d+)?)×45°$", t)
    if m_: t = m_.group(1)
    m_ = re.match(r"^\d+×\d+(?:,\d+)?=(\d+(?:,\d+)?)$", t)
    if m_: t = m_.group(1)
    m_ = re.match(r"^(\d+(?:,\d+)?)(?:±|[+-]\d)", t)
    if m_: t = m_.group(1)
    try: return float(t.replace(",", "."))
    except ValueError: return None


INTENT_STEP = 0.05


def derived_dims(texts, step=INTENT_STEP):
    out = []
    for t in texts:
        if not t: continue
        t0 = re.sub(r"^R", "", str(t).replace("*", "").strip())
        t0 = re.split(r"[±\+]", t0)[0]
        v = _pnum(t0)
        if v is None: continue
        if abs(v / step - round(v / step)) > 1e-6 and t not in out: out.append(t)
    return out


def star_size(txt, star):
    if not star: return txt
    m_ = re.match(r"^(.*?\d)(×\d+(?:,\d+)?°)$", txt)
    if m_: return m_.group(1) + star + m_.group(2)
    return txt + star


def _ranges(nums):
    nums = sorted(nums); out = []; i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1: j += 1
        out.append(str(nums[i]) if j == i else ("%d, %d" % (nums[i], nums[j]) if j == i + 1 else "%d–%d" % (nums[i], nums[j])))
        i = j + 1
    return ", ".join(out)


def _seg_cross(p1, p2, q1, q2, eps=1e-6):
    d1 = (p2[0] - p1[0], p2[1] - p1[1]); d2 = (q2[0] - q1[0], q2[1] - q1[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) < 1e-12: return None
    w = (q1[0] - p1[0], q1[1] - p1[1])
    t = (w[0] * d2[1] - w[1] * d2[0]) / den
    u = (w[0] * d1[1] - w[1] * d1[0]) / den
    if -eps <= t <= 1 + eps and -eps <= u <= 1 + eps: return t, u
    return None


def segments_cross(p1, p2, q1, q2, eps=1e-6):
    r = _seg_cross(p1, p2, q1, q2)
    if not r: return False
    t, u = r
    return eps < t < 1 - eps and eps < u < 1 - eps


def _inside_clash(pl, pb, axis, others):
    o = 1 - axis
    sgn = 1 if axis == 0 else -1
    for dd in (0.0, 1.5 * sgn, 3.0 * sgn, 5.0 * sgn):
        qa = list(pb); qb = list(pl); qa[o] += dd; qb[o] += dd
        for c, d in others:
            r = _seg_cross(tuple(qa), tuple(qb), tuple(c), tuple(d))
            if r and 1e-3 < r[0] < 1 - 1e-3: return True
    return False


def label_obstacles(sh, view_boxes=None):
    a = sh.anno()
    boxes = [ImageBox(b) for b in (view_boxes or {}).values()] + [b for k_, b in a["boxes"]] + [d_["box"] for d_ in a["dims"]]
    boxes += [l_["box"] for l_ in a["leaders"]]
    grid = SegGrid([s_ for d_ in a["dims"] for s_ in d_["segs"]] + [l_["seg"] for l_ in a["leaders"]])
    return boxes, grid


def split_stack(h, tol=0.01):
    segs = sorted(h["segs"], key=lambda s: min(s["t0"], s["t1"]))
    groups, cur, lo, hi = [], [], None, None
    for s in segs:
        a, b = min(s["t0"], s["t1"]), max(s["t0"], s["t1"])
        if cur and a > hi + tol:
            groups.append((cur, lo, hi)); cur = []
        if not cur: lo, hi = a, b
        cur.append(s); hi = max(hi, b)
    if cur: groups.append((cur, lo, hi))
    if len(groups) <= 1: return [h]
    out = []
    for sg, lo, hi in groups:
        g = dict(h); g["segs"] = sg; g["tmin"] = lo; g["tmax"] = hi
        g["open0"] = h["open0"] if abs(lo - h["tmin"]) < tol else True
        g["open1"] = h["open1"] if abs(hi - h["tmax"]) < tol else True
        g["split_from"] = (h["tmin"], h["tmax"])
        out.append(g)
    return out


def hole_record(h, h7=(6.0,), cfg=None, threaded_ok=True):
    cfg = cfg or {}
    segs = h["segs"]
    cyl = [s for s in segs if s["kind"] == "cyl"]
    cones = [s for s in segs if s["kind"] == "cone"]
    if not cyl: return None
    tol = 1e-3
    warn = []
    tmin, tmax = h["tmin"], h["tmax"]

    def d_at(t):
        best = 0
        for s in cyl:
            if abs(s["t0"] - t) < tol or abs(s["t1"] - t) < tol: best = max(best, s["d"])
        for s in cones:
            for tt, dd in s.get("ends", []):
                if abs(tt - t) < tol: best = max(best, dd)
        return best
    through = bool(h["open0"] and h["open1"])
    entry0 = (d_at(tmin) >= d_at(tmax)) if through else bool(h["open0"])
    te, tf = (tmin, tmax) if entry0 else (tmax, tmin)
    dist = lambda s: abs((s["t0"] + s["t1"]) / 2 - te)
    dmin = min(s["d"] for s in cyl)
    dmax = max([s["d"] for s in cyl] + [dd for s in cones for tt, dd in s.get("ends", [])])
    core = [s for s in cyl if abs(s["d"] - dmin) < tol]
    l1 = sum(abs(s["t1"] - s["t0"]) for s in core)
    big = sorted([s for s in cyl if s["d"] > dmin + tol], key=dist)
    ec = [s for s in cones if any(abs(tt - te) < tol for tt, dd in s.get("ends", []))]
    ec = ec[0] if ec else None
    phi = abs(ec["ang"]) if ec else None
    d2c = max(dd for tt, dd in ec["ends"]) if ec else None
    l4 = abs(ec["ends"][0][0] - ec["ends"][1][0]) if ec else None

    if ec and not through and (d2c - dmin) / 2 <= max(0.5, 0.1 * dmin) + 1e-6:
        l1 += l4
    th = h.get("thread") or {}
    size = th.get("size")
    if size: size = size.replace(".", ",")
    if not size and threaded_ok and not _near(dmin, CLEAR) and not any(abs(dmin - x) < 1e-3 for x in h7):
        size = _near(dmin, DRILL)
    rec = {"through": through, "entry0": entry0, "te": te, "tf": tf, "dmin": dmin, "dmax": dmax,
           "d_te": d_at(te), "d_tf": d_at(tf), "thread": size, "dnom": None, "l1": l1, "warn": warn, "type": None}
    tcls = cfg.get("thread_class", "6H")
    if size:
        dnom = _pnum(size[1:])
        rec["dnom"] = dnom
        pitch = th.get("pitch")
        z = size
        if pitch and abs(pitch - COARSE.get(size, pitch)) > 1e-6: z += "×" + num(pitch)
        zt = "%s-%s" % (z, tcls) if tcls else z
        thr_through = th.get("through", through)

        if thr_through and th.get("length") is not None and th.get("thread_depth_type") not in (None, "Hole Depth") \
                and th["length"] < l1 - 1e-3:
            thr_through = False
            sp_ = th.get("span")
            if sp_ and abs(sp_[1] - tmax) < tol and abs(sp_[0] - tmin) > tol: entry0 = False
            elif sp_ and abs(sp_[0] - tmin) < tol: entry0 = True
            else: warn.append("%s: резьба короче сквозного отверстия, сторона начала резьбы не экспортирована (thread['span']) — "
                              "принята сторона входа сверла, подтвердить" % size)
            te, tf = (tmin, tmax) if entry0 else (tmax, tmin)
            rec.update(entry0=entry0, te=te, tf=tf, d_te=d_at(te), d_tf=d_at(tf))
        if big:
            txt = SEE_SECTION; warn.append("резьба с цековкой — сочетания нет в таблице ГОСТ 2.318, нужен разрез")
        elif thr_through:
            if ec:
                txt = "%s/Ø%s×%s°" % (zt, num(d2c), num(phi, 0))
            else:
                txt = zt
        else:
            L1 = th.get("drill_depth") or l1
            L2 = th.get("length")
            if L2 is None:
                if cfg.get("thread_l2", "assume") == "section":
                    txt = SEE_SECTION
                    warn.append("%s: длина резьбы не экспортирована (hole['thread']) — запись «см. разрез»" % size)
                    rec["txt"] = txt; rec["type"] = None
                    return rec
                P = COARSE.get(size, 1.0)
                L2 = math.floor((L1 - 3 * P) * 2) / 2
                warn.append("%s: длина резьбы не экспортирована (hole['thread'] нет); глубина сверления l1 = %s — "
                            "длина цилиндра сверла, длина резьбы l2 = l1 − 3P = %s принята (ASSUMED), подтвердить"
                            % (size, num(L1), num(L2)))
                if L2 <= 0:
                    rec["txt"] = SEE_SECTION; return rec
            if ec:
                if (d2c - dnom) / 2 <= 1.0 + 1e-6:
                    tail = "/%s×%s°" % (num(l4), num(phi / 2, 0))
                else:
                    tail = None
            else:
                tail = ""
            if tail is None:
                txt = SEE_SECTION; warn.append("глухая резьба с зенковкой — нет в таблице ГОСТ 2.318, нужен разрез")
            elif L2 >= L1 - 1e-6:
                txt = "%s×%s%s" % (zt, num(L2), tail)
            else:
                txt = "%s×%s-%s%s" % (zt, num(L2), num(L1), tail)
    else:
        d1 = "Ø%s%s" % (num(dmin), "H7" if any(abs(dmin - x) < 1e-3 for x in h7) else "")
        inner = [s for s in cones if s is not ec and not (not through and any(abs(tt - tf) < tol for tt, dd in s["ends"]))]
        if not big and not ec:
            txt = d1 if through else "%s×%s" % (d1, num(l1))
        elif len(big) == 1 and through and not ec:
            b = big[0]
            step = [s for s in inner if any(abs(dd - b["d"]) < 1e-3 for tt, dd in s["ends"])]
            if step and abs(step[0]["ang"]) <= 100:
                txt = "%s/Ø%s×%s×%s°" % (d1, num(b["d"]), num(abs(b["t1"] - b["t0"])), num(abs(step[0]["ang"]), 0))
            else:
                txt = "%s/Ø%s×%s" % (d1, num(b["d"]), num(abs(b["t1"] - b["t0"])))
        elif not big and ec:
            chamfer = (d2c - dmin) / 2 <= max(0.5, 0.1 * dmin) + 1e-6
            if chamfer:
                tail = "%s×%s°" % (num(l4), num(phi / 2, 0))
                txt = ("%s/%s" % (d1, tail)) if through else ("%s×%s-%s" % (d1, num(l1), tail))
            elif through:
                txt = "%s/Ø%s×%s°" % (d1, num(d2c), num(phi, 0))
            else:
                txt = SEE_SECTION; warn.append("глухое отверстие с зенковкой — нет в таблице ГОСТ 2.318, нужен разрез")
        else:
            txt = SEE_SECTION
            warn.append("отверстие %s: %d ступени%s%s — сочетания нет в таблице ГОСТ 2.318, нужен разрез"
                        % (d1, len(big) + 1, ", зенковка" if ec else "", ", глухое" if not through else ""))
    rec["txt"] = txt
    rec["type"] = gost2318_type(txt)
    return rec


def describe_hole(h, frame_t, h7=(6.0,), threaded_ok=True, cfg=None):
    r = hole_record(h, h7, cfg, threaded_ok)
    if not r: return None
    sgn = (1 if not r["entry0"] else -1) * (1 if dot(h["a"], frame_t) > 0 else -1)
    return r["txt"], sgn, r["txt"]


class _VG:
    def __init__(self, v):
        self.bb = v["bb"]
        self.vis = [pl for k in ("vh", "vo") for pl in v.get(k, [])]
        self.hid = [pl for k in ("hh", "ho") for pl in v.get(k, [])]
        self.segs = [(tuple(pl[i]), tuple(pl[i + 1])) for pl in self.vis for i in range(len(pl) - 1)]
        self.hsegs = [(tuple(pl[i]), tuple(pl[i + 1])) for pl in self.hid for i in range(len(pl) - 1)]
        self.tsegs = [(tuple(pl[i]), tuple(pl[i + 1])) for pl in v.get("vs", []) for i in range(len(pl) - 1)]

    def on_line(self, axis, val, tol=0.05, hidden=False):
        S_ = self.hsegs if hidden else self.segs
        return [(a, b) for a, b in S_ if abs(a[axis] - val) < tol and abs(b[axis] - val) < tol]

    def edge_near(self, axis, val, inward, depth=1.0):
        o = 1 - axis
        size = (self.bb[2 + o] - self.bb[o]) or 1
        lines = {}
        for a, b in self.segs:
            if abs(a[axis] - b[axis]) < 0.05 and 0 <= (a[axis] - val) * inward <= depth + 1e-6:
                lines.setdefault(round(a[axis], 2), []).append((a, b))
        for c in sorted(lines, key=lambda c: abs(c - val)):
            if sum(abs(b[o] - a[o]) for a, b in lines[c]) >= 0.2 * size:
                return c, lines[c]
        return None, []

    def ext_point(self, axis, val, other_max, hidden=False, rng=None):
        o = 1 - axis
        if rng is not None:
            lo_, hi_ = rng
            pts = []
            for a, b in self.on_line(axis, val, hidden=hidden):
                s0, s1 = sorted((a[o], b[o]))
                if min(s1, hi_) - max(s0, lo_) < 1e-6: continue
                for w in (max(s0, lo_), min(s1, hi_)):
                    q = [0.0, 0.0]; q[axis] = val; q[o] = w; pts.append(tuple(q))
            if pts:
                return max(pts, key=lambda p: p[o]) if other_max else min(pts, key=lambda p: p[o])
        pts = [p for s in self.on_line(axis, val, hidden=hidden) for p in s]
        if not pts:
            near = [p for s in (self.hsegs if hidden else self.segs) for p in s if abs(p[axis] - val) < 0.3]
            pts = near
        if not pts: return None
        q = max(pts, key=lambda p: p[o]) if other_max else min(pts, key=lambda p: p[o])

        q = list(q); q[axis] = val
        return tuple(q)

    def n_crosses(self, p, q, skip_line=None):
        n = 0
        for a, b in self.segs:
            if skip_line and abs(a[skip_line[0]] - skip_line[1]) < 0.05 and abs(b[skip_line[0]] - skip_line[1]) < 0.05:
                continue
            r = _seg_cross(p, q, a, b)
            if r and 1e-3 < r[0] <= 1 + 1e-6: n += 1
        return n

    def crosses(self, p, q, skip_line=None):
        for a, b in self.segs:
            if skip_line and abs(a[skip_line[0]] - skip_line[1]) < 0.05 and abs(b[skip_line[0]] - skip_line[1]) < 0.05:
                continue
            r = _seg_cross(p, q, a, b)
            if r and 1e-3 < r[0] <= 1 + 1e-6:
                return True
        return False


MIN_GAP = 0.8
PAR_SIN = math.sin(math.radians(3.0))


class _SegIndex:
    def __init__(self, cell):
        self.cell = cell; self.g = {}; self.segs = []

    def _cells(self, p, q, pad):
        c = self.cell
        for cx in range(int(math.floor((min(p[0], q[0]) - pad) / c)), int(math.floor((max(p[0], q[0]) + pad) / c)) + 1):
            for cy in range(int(math.floor((min(p[1], q[1]) - pad) / c)), int(math.floor((max(p[1], q[1]) + pad) / c)) + 1):
                yield cx, cy

    def add(self, p, q):
        i = len(self.segs); self.segs.append((tuple(p), tuple(q)))
        for key in self._cells(p, q, 0): self.g.setdefault(key, []).append(i)

    def near(self, p, q, pad):
        seen = set()
        for key in self._cells(p, q, pad):
            for i in self.g.get(key, ()):
                if i not in seen:
                    seen.add(i); yield self.segs[i]


def _covered(p, q, idx, tol):
    L = math.hypot(q[0] - p[0], q[1] - p[1])
    if L < 1e-9: return L, []
    ux, uy = (q[0] - p[0]) / L, (q[1] - p[1]) / L
    out = []
    for a, b in idx.near(p, q, tol):
        L2 = math.hypot(b[0] - a[0], b[1] - a[1])
        if L2 < 1e-9 or abs(ux * (b[1] - a[1]) - uy * (b[0] - a[0])) / L2 > PAR_SIN: continue
        ta = (a[0] - p[0]) * ux + (a[1] - p[1]) * uy; da = -(a[0] - p[0]) * uy + (a[1] - p[1]) * ux
        tb = (b[0] - p[0]) * ux + (b[1] - p[1]) * uy; db = -(b[0] - p[0]) * uy + (b[1] - p[1]) * ux
        if tb < ta: ta, tb, da, db = tb, ta, db, da
        lo, hi = max(0.0, ta), min(L, tb)
        if hi - lo < 1e-9: continue

        if tb - ta > 1e-9:
            d0 = da + (db - da) * (lo - ta) / (tb - ta); d1 = da + (db - da) * (hi - ta) / (tb - ta)
        else:
            d0 = d1 = da
        if abs(d0) < tol and abs(d1) < tol: out.append((lo, hi)); continue
        if abs(d1 - d0) < 1e-12: continue
        ts = sorted(lo + (hi - lo) * (s - d0) / (d1 - d0) for s in (-tol, tol))
        a_, b_ = max(lo, ts[0]), min(hi, ts[1])
        if b_ - a_ > 1e-9: out.append((a_, b_))
    out.sort(); merged = []
    for lo, hi in out:
        if merged and lo <= merged[-1][1] + 1e-9: merged[-1][1] = max(merged[-1][1], hi)
        else: merged.append([lo, hi])
    return L, merged


def _clip_against(pl, idx, tol, min_len):
    pieces, cur, removed = [], [], 0.0
    for i in range(len(pl) - 1):
        p, q = pl[i], pl[i + 1]
        L, cov = _covered(p, q, idx, tol)
        if L < 1e-9: continue
        keep, t = [], 0.0
        for lo, hi in cov:
            if lo > t: keep.append((t, lo))
            t = max(t, hi)
        if t < L: keep.append((t, L))
        removed += L - sum(b - a for a, b in keep)
        at = lambda s: [p[0] + (q[0] - p[0]) * s / L, p[1] + (q[1] - p[1]) * s / L]
        for a, b in keep:
            if a > 1e-9 or not cur:
                if cur: pieces.append(cur)
                cur = [at(a)]
            cur.append(at(b))
            if b < L - 1e-9:
                pieces.append(cur); cur = []
        if not keep and cur:
            pieces.append(cur); cur = []
    if cur: pieces.append(cur)
    plen = lambda c: sum(math.hypot(c[j + 1][0] - c[j][0], c[j + 1][1] - c[j][1]) for j in range(len(c) - 1))
    out = []
    for c in pieces:
        if len(c) >= 2 and plen(c) >= min_len: out.append(c)
        else: removed += plen(c) if len(c) >= 2 else 0.0
    return out, removed


def _pl_len(pl):
    return sum(math.hypot(pl[j + 1][0] - pl[j][0], pl[j + 1][1] - pl[j][1]) for j in range(len(pl) - 1))


def declutter_lines(vis, hid, thin, tol, min_len):
    cell = max(tol * 4, 0.5)
    idx = _SegIndex(cell)
    for pl in vis:
        for i in range(len(pl) - 1): idx.add(pl[i], pl[i + 1])
    st = {"hidden_in": len(hid), "hidden_len_in": sum(_pl_len(p) for p in hid), "hidden_removed_len": 0.0,
          "thin_in": len(thin), "thin_removed_len": 0.0}
    out_h = []
    for pl in sorted(hid, key=lambda p: -_pl_len(p)):
        ps, rem = _clip_against(pl, idx, tol, min_len)
        st["hidden_removed_len"] += rem
        for c in ps:
            out_h.append(c)
            for i in range(len(c) - 1): idx.add(c[i], c[i + 1])
    out_t = []
    for pl in sorted(thin, key=lambda p: -_pl_len(p)):
        ps, rem = _clip_against(pl, idx, tol, min_len)
        st["thin_removed_len"] += rem
        for c in ps:
            out_t.append(c)
            for i in range(len(c) - 1): idx.add(c[i], c[i + 1])
    st["hidden_out"] = len(out_h); st["thin_out"] = len(out_t)
    return out_h, out_t, st


def _wrap2(sh, s, w1, w2, size):
    words, s = [], say(s)
    for w_ in s.split(" "):
        while sh.twidth(w_, size) > w2 and len(w_) > 1:
            k = len(w_)
            while k > 1 and sh.twidth(w_[:k], size) > w2: k -= 1
            words.append(w_[:k]); w_ = w_[k:]
        words.append(w_)
    lines, cur, width = [], "", w1
    for w_ in words:
        t = (cur + " " + w_).strip()
        if sh.twidth(t, size) <= width or not cur: cur = t
        else:
            lines.append(cur); cur = w_; width = w2
    if cur: lines.append(cur)
    return lines or [""]


def _spaced(sh, x, y, word, size):
    for ch in word:
        sh.text(x, y, ch, size); x += sh.twidth(ch, size) + 0.45 * size
    return x


def tt_order(items, auto=(), infer=True, rank_dims=False):
    out = []
    for src, lst in (("cfg", items), ("auto", auto)):
        for it in lst:
            if isinstance(it, dict):
                g = it.get("group") or "quality"; tx = it["text"]; s_ = src
            else:
                tx = it; g = None; s_ = src
                if infer:
                    if re.search(r"не указанные на чертеже|^порядок [^—]*— по |остальное — по", tx, re.I):
                        g = "refs_kd"
                    else:
                        hits = [(m.start(), i, gg) for i, (gg, rx) in enumerate(_TT_KEYS) for m in [re.search(rx, tx, re.I)] if m]
                        if hits: g = min(hits)[2]
                    s_ = "inferred" if src == "cfg" else src
                g = g or "quality"
            if g not in TT_GROUPS: g = "quality"
            out.append((g, tx, s_))
    order = {g: i for i, g in enumerate(TT_GROUPS)}
    return sorted(out, key=lambda q: (order[q[0]], _dims_rank(q[1]) if rank_dims and q[0] == "dims" else 0))


_DIMS_RANK = [
    (2, r"(?=.*допуск)(?=.*(плоскостн|прямолинейн|параллельн|перпендикулярн|позиционн|соосн|симметричн|биени))"),
    (1, r"общие допуски|предельн\w* отклонени|допуск\w* размер|\bIT\d"),
]


def _dims_rank(text):
    for rank, rx in _DIMS_RANK:
        if re.search(rx, text, re.I): return rank
    return 0


def tt_lines(sh, texts, width, size=3.5, indent=12.5):
    out = []
    for i, s in enumerate(texts, 1):
        ls = _wrap2(sh, "%d %s" % (i, s), width - indent, width, size)
        out.append((indent, ls[0])); out += [(0, l_) for l_ in ls[1:]]
    return out


def draw_tt_column(sh, x, ybot, tt, tc=None, size=3.5, pitch=6.0, report=None):
    W = column_width(); x0 = x + 2
    y = ybot
    boxes = []

    def block(texts, head):
        nonlocal y
        ls = tt_lines(sh, texts, W, size)
        h = len(ls) * pitch + (pitch if head else 0)
        yy = y + h
        top = yy
        if head:
            sh.text(x0 + W / 2, yy - size - 1.5, head, size, "center"); yy -= pitch
        for dx, ln in ls:
            sh.text(x0 + dx, yy - size - 1.5, ln, size); yy -= pitch
        boxes.append((x0, y, x0 + W, top))
        y = top
    if tt:
        block(tt, "Технические требования" if tc else None)
    if tc:
        y += 8
        block(tc, "Техническая характеристика")
    sh.anno()["boxes"] += [("tt", b) for b in boxes]
    return y


def tt_height(sh, tt, tc=None, size=3.5, pitch=6.0):
    h = 0
    if tt: h += len(tt_lines(sh, tt, column_width(), size)) * pitch + (pitch if tc else 0)
    if tc: h += 8 + len(tt_lines(sh, tc, column_width(), size)) * pitch + pitch
    return h


def draw_table(sh, x, ytop, num_, title, widths, head, rows, size=3.5, row_h=7.0, note=None, draw=True,
               align="left", cont=False, title_maxw=None, wrap=False):
    t = sh.thin()
    W = sum(widths)
    y = ytop - 4.5
    if draw:
        if cont:
            sh.text(x, y, "Продолжение таблицы %d" % num_, 3.5)
        elif not standard().spaced:
            sh.text(x, y, "Таблица %d — %s" % (num_, title), 3.5, maxw=title_maxw or W)
        else:
            xe = _spaced(sh, x, y, "Таблица", 3.5)
            sh.text(xe + 0.5, y, "%d — %s" % (num_, title), 3.5, maxw=(title_maxw or W) - (xe - x) - 1)
    y -= 2.0
    hl = [_wrap2(sh, h_, cw - 2, cw - 2, size) for h_, cw in zip(head, widths)]
    nl = max(len(l_) for l_ in hl)
    hh = nl * (size + 2) + 2
    ytab = y
    if draw:
        xx = x
        for cw, l_ in zip(widths, hl):
            pt = (hh - (len(l_) * size + (len(l_) - 1) * 2)) / 2
            for i, ln in enumerate(l_):
                sh.text(xx + cw / 2, y - pt - size - i * (size + 2), ln, size, "center", maxw=cw - 1.5)
            xx += cw
    y -= hh
    if draw: sh.line(x, y, x + W, y, t)
    y -= 1.0
    if draw: sh.line(x, y, x + W, y, t)
    cells_rec = []
    for r in rows:
        cells = [(_wrap2(sh, str(v), cw - 2, cw - 2, size) if wrap and sh.twidth(str(v), size) > cw - 2 else [str(v)])
                 for cw, v in zip(widths, r)]
        rh = row_h + (max(len(c_) for c_ in cells) - 1) * (size + 2) if cells else row_h
        xc_ = x; row_rec = []
        for cw, lines in zip(widths, cells):
            row_rec.append({"box": (xc_, y - rh, xc_ + cw, y), "lines": list(lines)}); xc_ += cw
        cells_rec.append(row_rec)
        if draw:
            xx = x
            for cw, lines in zip(widths, cells):
                for i_, v in enumerate(lines):
                    yb = y - row_h + (row_h - size) / 2 - i_ * (size + 2)
                    if align == "center":
                        sh.text(xx + cw / 2, yb, v, size, "center", maxw=cw - 1.5)
                    else:
                        sh.text(xx + 1, yb, v, size, maxw=cw - 2)
                xx += cw
        y -= rh
        if draw: sh.line(x, y, x + W, y, t)
    ybody = y
    if note:
        nl_ = []
        first = True
        for para in note:
            ls = _wrap2(sh, ("Примечание — " if first else "") + para, W - 12.5 - 2 - 12, W - 2, 2.5)
            first = False
            nl_ += [(12.5 if i == 0 else 0, s_) for i, s_ in enumerate(ls)]
        if draw:
            yy = y
            for i, (dx, s_) in enumerate(nl_):
                yy -= 4.5
                if i == 0 and s_.startswith("Примечание — "):
                    xe = _spaced(sh, x + 1 + dx, yy, "Примечание", 2.5)
                    sh.text(xe + 0.3, yy, s_[len("Примечание"):], 2.5)
                else:
                    sh.text(x + 1 + dx, yy, s_, 2.5)
        y -= 4.5 * len(nl_) + 1.5
        if draw: sh.line(x, y, x + W, y, t)
    if draw:
        xx = x
        sh.line(x, ytab, x + W, ytab, t)
        for i, cw in enumerate(widths + [0]):
            sh.line(xx, ytab, xx, ybody if 0 < i < len(widths) else y, t)
            xx += cw
        sh.anno()["boxes"].append(("table", (x, y, x + W, ytop)))

        sh.anno().setdefault("tables", []).append({"num": num_, "title": title, "head": [str(h_) for h_ in head],
                                                   "rows": [[str(v) for v in r] for r in rows], "cells": cells_rec,
                                                   "cont": cont, "box": (x, y, x + W, ytop)})
    return y


BEND_LAYER_RX = r"BEND|СГИБ|FOLD"

SHEET_RX = re.compile(r"\s*Лист\s+([0-9]+(?:[.,][0-9]+)?)(?![0-9.,])")
_CONT_LT = ("", "CONTINUOUS", "BYBLOCK", "BYLAYER")
_DXF_UNITS = {0: 1.0, 4: 1.0, 1: 25.4, 2: 304.8, 5: 10.0, 6: 1000.0}


def _poly_area(pl):
    return 0.5 * sum(pl[i][0] * pl[(i + 1) % len(pl)][1] - pl[(i + 1) % len(pl)][0] * pl[i][1] for i in range(len(pl)))


def _chain_pieces(pieces, tol=1e-3):
    eq = lambda a, b: abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol
    rest = [list(p) for p in pieces if len(p) >= 2]
    loops, opens = [], []
    while rest:
        cur = rest.pop(0)
        grown = True
        while grown and not (len(cur) > 2 and eq(cur[0], cur[-1])):
            grown = False
            for i, p in enumerate(rest):
                if eq(cur[-1], p[0]): cur += p[1:]
                elif eq(cur[-1], p[-1]): cur += p[::-1][1:]
                elif eq(cur[0], p[-1]): cur = p[:-1] + cur
                elif eq(cur[0], p[0]): cur = p[::-1][:-1] + cur
                else: continue
                rest.pop(i); grown = True; break
        if len(cur) > 2 and eq(cur[0], cur[-1]): loops.append(cur[:-1])
        else: opens.append(cur)
    return loops, opens


def load_flat(fc):
    notes = []
    pieces, closed, circles, arcs, bends = [], [], [], [], []
    if fc.get("dxf"):
        import ezdxf
        from ezdxf import path as ezpath
        doc = ezdxf.readfile(fc["dxf"])
        u = doc.header.get("$INSUNITS", 0)
        f = _DXF_UNITS.get(u)
        if f is None:
            notes.append("DXF: единицы $INSUNITS = %s не поддержаны — принято мм" % u); f = 1.0
        elif u == 0:
            notes.append("DXF: единицы не заданы ($INSUNITS = 0) — принято мм")
        lay_lt = {l.dxf.name.upper(): (l.dxf.get("linetype", "") or "").upper() for l in doc.layers}
        c_lay = (fc.get("layer") or "").upper() or None
        b_rx = fc.get("bend_layer") or BEND_LAYER_RX
        skipped = {}

        def walk(ents):
            for e in ents:
                t = e.dxftype()
                if t == "INSERT":
                    walk(e.virtual_entities()); continue
                lay = e.dxf.get("layer", "0").upper()
                lt = (e.dxf.get("linetype", "BYLAYER") or "BYLAYER").upper()
                if lt == "BYLAYER": lt = lay_lt.get(lay, "")
                if t not in ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "ELLIPSE", "SPLINE"):
                    skipped[t] = skipped.get(t, 0) + 1; continue
                is_bend = t == "LINE" and (re.search(b_rx, lay, re.I) or lt not in _CONT_LT) and lay != c_lay
                if is_bend:
                    if not fc.get("bends"):
                        bends.append(((e.dxf.start[0] * f, e.dxf.start[1] * f), (e.dxf.end[0] * f, e.dxf.end[1] * f)))
                    continue
                if (c_lay and lay != c_lay) or (not c_lay and lay == "DEFPOINTS"): continue
                if t == "CIRCLE":
                    circles.append((e.dxf.center[0] * f, e.dxf.center[1] * f, e.dxf.radius * f))
                if t == "ARC":
                    arcs.append((e.dxf.center[0] * f, e.dxf.center[1] * f, e.dxf.radius * f, e.dxf.start_angle, e.dxf.end_angle))
                p = ezpath.make_path(e)
                pts = [(q[0] * f, q[1] * f) for q in p.flattening(distance=0.005, segments=16)]
                if len(pts) < 2: continue
                is_closed = t == "CIRCLE" or (t in ("LWPOLYLINE", "POLYLINE") and e.closed)
                if is_closed or (len(pts) > 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6):
                    if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6: pts = pts[:-1]
                    closed.append(pts)
                else:
                    pieces.append(pts)
        walk(doc.modelspace())
        if skipped: notes.append("DXF: пропущены объекты %s (не геометрия контура)" % ", ".join("%s×%d" % kv for kv in sorted(skipped.items())))
        src = fc["dxf"]
    else:
        for pl in fc.get("contour") or []:
            pts = [tuple(map(float, q[:2])) for q in pl]
            if len(pts) >= 3:
                if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6: pts = pts[:-1]
                closed.append(pts)
            elif len(pts) == 2: pieces.append(pts)
        for cx, cy, r in fc.get("circles") or []:
            circles.append((cx, cy, r))
            n = max(24, int(2 * math.pi * r / 0.2))
            closed.append([(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)])
        for cx, cy, r, a0, a1 in fc.get("arcs") or []:
            arcs.append((cx, cy, r, a0, a1))
            sw = (a1 - a0) % 360 or 360
            n = max(8, int(math.radians(sw) * r / 0.2))
            pieces.append([(cx + r * math.cos(math.radians(a0 + sw * i / n)), cy + r * math.sin(math.radians(a0 + sw * i / n))) for i in range(n + 1)])
        src = "list"
    if fc.get("bends"):
        bends = [(tuple(map(float, a[:2])), tuple(map(float, b[:2]))) for a, b in fc["bends"]]
    loops, opens = _chain_pieces(pieces)
    loops = closed + loops
    rot = fc.get("rotate") or 0
    if rot:
        ca, sa = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        R = lambda p: (p[0] * ca - p[1] * sa, p[0] * sa + p[1] * ca)
        loops = [[R(p) for p in pl] for pl in loops]; opens = [[R(p) for p in pl] for pl in opens]
        bends = [(R(a), R(b)) for a, b in bends]
        circles = [R((cx, cy)) + (r,) for cx, cy, r in circles]
        arcs = [R((cx, cy)) + (r, a0 + rot, a1 + rot) for cx, cy, r, a0, a1 in arcs]
    if not loops and not opens:
        raise ContentRuleError("контур заготовки (указание flat): нет геометрии контура (%s)" % (
            "contour / circles / arcs пусты" if src == "list" else "файл %s" % src))
    pts = [p for pl in loops + opens for p in pl]
    bb = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    if opens: notes.append("контур развёртки не замкнут: %d разомкнутых цепочек" % len(opens))
    ar = sorted((abs(_poly_area(pl)) for pl in loops), reverse=True)
    area = (ar[0] - sum(ar[1:])) if ar else 0.0
    return {"loops": loops, "open": opens, "circles": circles, "arcs": arcs, "bends": bends, "bb": bb, "area": area,
            "src": src, "notes": notes}


def unfolded_sign(sh, cx, y, h=5.0):
    t = sh.thin()
    r = h / 2
    xc = cx - 0.7
    tip = xc + r + 1.4
    sh.circle(xc, y + r, r, t)
    sh.line(xc, y, tip, y, t)
    sh.line(tip - 1.06, y + 1.06, tip, y, t)
    sh.line(tip - 1.06, y - 1.06, tip, y, t)
    box = (xc - r, y - 1.06, tip, y + h)
    sh.anno()["boxes"].append(("flat_sign", box))
    return box


def chain2_poly(sh, pts, t=None, dash=8.0, gap=1.2, dot=0.4, close=False):
    t = t or sh.thin()
    pts = list(pts) + ([pts[0]] if close else [])
    pat = [(dash, True), (gap, False), (dot, True), (gap, False), (dot, True), (gap, False)]
    i, left = 0, pat[0][0]
    for a, b in zip(pts[:-1], pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-9: continue
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        s = 0.0
        while s < L - 1e-9:
            step = min(left, L - s)
            if pat[i][1]:
                sh.line(a[0] + ux * s, a[1] + uy * s, a[0] + ux * (s + step), a[1] + uy * (s + step), t)
            s += step; left -= step
            if left <= 1e-9:
                i = (i + 1) % len(pat); left = pat[i][0]


KEY = lambda v: int(round(v * 100))
AXIS_NAME = ("X", "Y", "Z")
SPLINE_SURF = ("BSplineSurface", "BezierSurface", "OffsetSurface", "SurfaceOfRevolution", "SurfaceOfExtrusion")
SPLINE_FIT = 0.001
NUM_CLEAR = 1.0
MARK_CLEAR = 0.8


def _record(x):
    for k in range(5):
        if abs(round(x, k) - x) < 1e-4:
            return round(x, k)
    return x


def _on_mark_line(C, d, a, b, tol=1e-6):
    return all(abs((P[0] - C[0]) * d[1] - (P[1] - C[1]) * d[0]) <= tol for P in (a, b))


def mark_stroke_findings(C, d, e, lines, contour, step=0.05):
    E = (C[0] + d[0] * e, C[1] + d[1] * e)
    box = (min(C[0], E[0]) - MARK_CLEAR, min(C[1], E[1]) - MARK_CLEAR, max(C[0], E[0]) + MARK_CLEAR, max(C[1], E[1]) + MARK_CLEAR)
    near = lambda a, b: not (max(a[0], b[0]) < box[0] or min(a[0], b[0]) > box[2] or max(a[1], b[1]) < box[1] or min(a[1], b[1]) > box[3])
    out = []
    dc = [_pt_seg_dist(E, a, b) for a, b in contour if near(a, b) and not _on_mark_line(C, d, a, b)]
    if dc and min(dc) < MARK_CLEAR - 1e-9:
        out.append(("end", min(dc)))
    n = max(1, int(round(e / step)))
    worst = None
    for a, b in lines:
        if not near(a, b) or _on_mark_line(C, d, a, b):
            continue
        xs = []
        r_ = _seg_cross(C, E, a, b)
        if r_: xs.append(r_[0] * e)
        run, best, dmin = 0.0, 0.0, None
        for i in range(n + 1):
            s = e * i / n
            P = (C[0] + d[0] * s, C[1] + d[1] * s)
            dd = _pt_seg_dist(P, a, b)
            if dd < MARK_CLEAR - 1e-9 and all(abs(s - x) > MARK_CLEAR for x in xs):
                run += e / n; best = max(best, run); dmin = dd if dmin is None else min(dmin, dd)
            else:
                run = 0.0
        if best > MARK_CLEAR + 1e-9 and (worst is None or dmin < worst):
            worst = dmin
    if worst is not None:
        out.append(("along", worst))
    return out


class _UF:
    def __init__(self):
        self.p = {}

    def f(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]; a = self.p[a]
        return a

    def link(self, a, b):
        self.p[self.f(KEY(a))] = self.f(KEY(b))

    def same(self, a, b):
        return self.f(KEY(a)) == self.f(KEY(b))


def _chamfer_count(e):
    fs = [f for f in e.get("faces", []) if f.get("bb_main") and f.get("z")]
    if not fs: return int(e.get("n_edges") or 1)
    tol = 0.05
    touch = lambda a, b: all(a["bb_main"][i] <= b["bb_main"][i + 2] + tol and b["bb_main"][i] <= a["bb_main"][i + 2] + tol
                             for i in (0, 1)) and a["z"][0] <= b["z"][1] + tol and b["z"][0] <= a["z"][1] + tol
    par = list(range(len(fs)))

    def root(i):
        while par[i] != i: i = par[i]
        return i
    for i in range(len(fs)):
        for j in range(i + 1, len(fs)):
            if touch(fs[i], fs[j]): par[root(i)] = root(j)
    return len(set(root(i) for i in range(len(fs))))


def _implied_close(uf, links, ok=None):
    added, more = [], True
    while more:
        more = False
        for L in links:
            if uf.same(L["a"], L["b"]) or (ok is not None and not ok(L)): continue
            if all(uf.same(c, d) for c, d in L["conds"]):
                uf.link(L["a"], L["b"]); added.append(L); more = True
    return added


def _ax_map(frame, main):
    out = []
    for v in frame[:2]:
        m = None
        for j in range(3):
            c = dot(v, main[j])
            if abs(abs(c) - 1) < 1e-6: m = (j, 1 if c > 0 else -1)
        out.append(m)
    return out


def _hole_face(L, holes):
    n, c = L["n"], L["c"]
    for h in holes:
        a = h["a"]
        if abs(abs(dot(n, a)) - 1) > 1e-6: continue
        f = h["foot"]; d = [c[i] - f[i] for i in range(3)]
        along = dot(d, a); perp = math.sqrt(max(0.0, dot(d, d) - along * along))
        r = max([s.get("d", 0) / 2 for s in h["segs"]] + [dd / 2 for s in h["segs"] for tt, dd in s.get("ends", [])])
        if perp < r + 0.1 and L["area"] <= math.pi * r * r * 1.05 + 1e-6:
            bounds = [s["t0"] for s in h["segs"]] + [s["t1"] for s in h["segs"]]
            if any(abs(along - b) < 0.02 for b in bounds): return True
    return False


def _seg_box_dist(p, q, c):
    dx, dy = q[0] - p[0], q[1] - p[1]; L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((c[0] - p[0]) * dx + (c[1] - p[1]) * dy) / L2))
    return math.hypot(p[0] + t * dx - c[0], p[1] + t * dy - c[1])


def _leaders_meet(p, q, c, d, tol=0.5):
    if segments_cross(p, q, c, d): return True
    return min(_pt_seg_dist(p, c, d), _pt_seg_dist(q, c, d), _pt_seg_dist(c, p, q), _pt_seg_dist(d, p, q)) < tol


def _pt_seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]; L2 = dx * dx + dy * dy
    t_ = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(a[0] + t_ * dx - p[0], a[1] + t_ * dy - p[1])


def _tangent(line, p, c, r):
    (x0, y0), (x1, y1) = line["p"]
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1e-9 or r < 1e-9: return False
    if min(math.hypot(x0 - p[0], y0 - p[1]), math.hypot(x1 - p[0], y1 - p[1])) > 0.02: return False
    return abs((x1 - x0) * (p[0] - c[0]) + (y1 - y0) * (p[1] - c[1])) / (L * r) < 0.02


def _heading(s, last):
    p = s.get("p") or s.get("pts")
    if s["type"] == "arc":
        q = p[1 if last else 0]
        x, y = q[0] - s["c"][0], q[1] - s["c"][1]
        d = (-y, x) if s["sweep"] > 0 else (y, -x)
    else:
        a, b = (p[-2], p[-1]) if last else (p[0], p[1])
        d = (b[0] - a[0], b[1] - a[1])
    n = math.hypot(*d) or 1.0
    return d[0] / n, d[1] / n


def _rounds_corner(segs, s):
    if s["type"] != "arc" or abs(s["sweep"]) > 179.9 or len(segs) < 3: return False
    i = next((k for k, x in enumerate(segs) if x is s), None)
    if i is None: return False
    a, b = segs[i - 1], segs[(i + 1) % len(segs)]
    if "circle" in (a["type"], b["type"]): return False
    joints = ((_heading(a, True), _heading(s, False)), (_heading(s, True), _heading(b, False)))
    return all(u[0] * v[0] + u[1] * v[1] > 0.999 for u, v in joints)


def _const_axis(line):
    (x0, y0), (x1, y1) = line["p"]
    if abs(x0 - x1) < 1e-3: return 0
    if abs(y0 - y1) < 1e-3: return 1
    return None


def _fit_circle(pl):
    pts = [tuple(q) for q in pl]
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-9: pts = pts[:-1]
    if len(pts) < 6: return None
    sx = sy = sxx = syy = sxy = sz = sxz = syz = 0.0; n = len(pts)
    for x, y in pts:
        z = x * x + y * y
        sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y; sz += z; sxz += x * z; syz += y * z
    M = [[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]]; rhs = [-sxz, -syz, -sz]
    det = lambda m: (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                     + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    d0 = det(M)
    if abs(d0) < 1e-12: return None
    sol = []
    for j in range(3):
        Mj = [row[:] for row in M]
        for i in range(3): Mj[i][j] = rhs[i]
        sol.append(det(Mj) / d0)
    D, E, F = sol
    cx, cy = -D / 2, -E / 2
    r2 = cx * cx + cy * cy - F
    if r2 <= 0: return None
    R = math.sqrt(r2)
    dev = max(abs(math.hypot(x - cx, y - cy) - R) for x, y in pts)
    span = max(math.hypot(x - pts[0][0], y - pts[0][1]) for x, y in pts)
    if R > 1e4 or R - math.sqrt(max(0.0, R * R - (span / 2) ** 2)) < 0.05: return None
    return cx, cy, R, dev


def _on_arc(s, q):
    if s["type"] == "circle": return True
    a = math.degrees(math.atan2(q[1] - s["c"][1], q[0] - s["c"][0]))
    sw = s["sweep"]; a0 = s["a0"]
    d = (a - a0) % 360.0 if sw > 0 else (a0 - a) % 360.0
    return d <= abs(sw) + 1e-6


def feature_requirements(f):
    reqs, seen = [], set()

    def add(axis, v, pts=(), alt=(), what=""):
        k = (axis, KEY(v) if isinstance(v, (int, float)) else tuple(KEY(q) for q in v) if isinstance(v, tuple) else v)
        if k in seen and axis != "emd": return
        seen.add(k)
        reqs.append({"axis": axis, "v": v, "pts": [tuple(p) for p in pts], "alt": list(alt), "what": what})
    add(2, f["z0"], what="уровень"); add(2, f["z1"], what="уровень")
    segs = f["segs"]; n = len(segs)
    for i, s in enumerate(segs):
        if s["type"] == "line" and s.get("approx"):
            continue
        if s["type"] == "line":
            ax = _const_axis(s)
            p0, p1 = s["p"]
            if ax is not None:
                add(ax, p0[ax], (p0, p1), what="кромка")
            else:
                for q in (p0, p1):
                    add(0, q[0], (q,), what="конец наклонной кромки"); add(1, q[1], (q,), what="конец наклонной кромки")
        elif s["type"] in ("arc", "circle"):
            c, r = s["c"], s["r"]
            add("r", (c[0], c[1], r), what=("R%s" if s["type"] == "arc" else "Ø%s") % num(r if s["type"] == "arc" else 2 * r))
            reqs[-1]["seg"] = s
            waived = set()
            if s["type"] == "arc":
                for nb, p in ((segs[i - 1], s["p"][0]), (segs[(i + 1) % n], s["p"][1])):
                    if n > 1 and nb["type"] == "line" and _tangent(nb, p, c, r) and _const_axis(nb) is not None:
                        waived.add(_const_axis(nb))
            for ax in (0, 1):
                if ax in waived: continue
                alt = []; cut_apex = set()
                for sg in (1, -1):
                    q = list(c); q[ax] += sg * r
                    if _on_arc(s, q): alt.append((q[ax], tuple(q)))

                    else:
                        tl_ = [t_ for t_ in segs if t_["type"] == "line" and not t_.get("approx") and _const_axis(t_) == ax
                               and abs(t_["p"][0][ax] - q[ax]) < 1e-3
                               and min(t_["p"][0][1 - ax], t_["p"][1][1 - ax]) < c[1 - ax] + 2 * r
                               and max(t_["p"][0][1 - ax], t_["p"][1][1 - ax]) > c[1 - ax] - 2 * r]
                        if tl_:
                            e_ = min((pp_ for t_ in tl_ for pp_ in t_["p"]), key=lambda pp_: abs(pp_[1 - ax] - c[1 - ax]))
                            alt.append((q[ax], tuple(e_)))
                            cut_apex = cut_apex | {KEY(q[ax])}
                add(ax, c[ax], (), alt, what="центр дуги R%s" % num(r))
                if cut_apex: reqs[-1]["cut_apex"] = cut_apex
                reqs[-1]["circle"] = (KEY(c[0]), KEY(c[1]), KEY(r)); reqs[-1]["seg"] = s
        elif s["type"] == "curve":
            reqs.append({"axis": "emd", "v": None, "pts": [], "alt": [], "what": "сплайновый участок контура", "seg": s})
    return reqs


def section_hole_marks(holes, sd, h7=(6.0,), cfg=None):
    p, n = sd.get("plane") or (None, None)
    fr = sd.get("frame")
    if p is None or not fr: return []
    r, u = fr[0], fr[1]
    out = []
    for h in holes:
        a, f = h.get("a"), h.get("foot")
        if not a or not f or "tmin" not in h: continue
        if abs(dot(a, n)) > 1e-6 or abs(dot([f[i] - p[i] for i in range(3)], n)) > 1e-3: continue
        q = lambda t: (dot([f[i] + t * a[i] for i in range(3)], r), dot([f[i] + t * a[i] for i in range(3)], u))
        m = {"axis": (q(h["tmin"]), q(h["tmax"])), "thread": None}
        rec = hole_record(h, h7, cfg)
        if rec and rec.get("thread") and rec.get("dnom"):
            th = h.get("thread") or {}

            core_ = [s_ for s_ in h["segs"] if s_["kind"] == "cyl" and abs(s_["d"] - rec["dmin"]) < 1e-3]
            c0 = min(min(s_["t0"], s_["t1"]) for s_ in core_); c1 = max(max(s_["t0"], s_["t1"]) for s_ in core_)
            sg = 1 if rec["tf"] > rec["te"] else -1
            if th.get("span"):
                t0, t1 = sorted(th["span"])
            elif th.get("length") is not None:
                t0, t1 = sorted((rec["te"], rec["te"] + sg * th["length"]))
            elif rec["through"]:
                t0, t1 = c0, c1
            else:
                raise ContentRuleError(
                    "резьба %s отверстия %s (ось через %s) в разрезе: длина резьбы не экспортирована (thread span / length) — "
                    "тонкую линию по наружному диаметру и границу резьбы провести не до чего (ГОСТ 2.311 пп. 2б, 4); вершина "
                    "конуса сверла не подставляется — нужен экспорт длины резьбы"
                    % (rec["thread"], th.get("feature") or th.get("label") or "", ", ".join(num(x, 2) for x in h["foot"])))
            t0, t1 = max(t0, c0), min(t1, c1)
            if t1 - t0 > 1e-6:
                end = None
                for te_ in (t0, t1):
                    at_open = (abs(te_ - h["tmin"]) < 1e-3 and h.get("open0")) or (abs(te_ - h["tmax"]) < 1e-3 and h.get("open1"))
                    if not at_open: end = te_
                m["thread"] = {"t": (q(t0), q(t1)), "end": q(end) if end is not None else None, "d": rec["dnom"],
                               "d1": rec["dmin"], "P": th.get("pitch") or COARSE.get(rec["thread"], 1.0)}
        out.append(m)
    return out


def draw_section_holes(sh, marks, tr, k):
    T = sh.thin(); na = nt = 0
    for m in marks:
        (x0, y0), (x1, y1) = tr([m["axis"][0]])[0], tr([m["axis"][1]])[0]
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 1e-6: continue
        dx, dy = (x1 - x0) / L, (y1 - y0) / L
        a0 = (x0 - 3 * dx, y0 - 3 * dy); a1 = (x1 + 3 * dx, y1 + 3 * dy)
        if L + 6 < 12: sh.line(a0[0], a0[1], a1[0], a1[1], T)
        else: sh.chain_line(a0[0], a0[1], a1[0], a1[1], T)
        na += 1
        th = m.get("thread")
        if not th: continue
        px, py = -dy, dx
        off = th["d1"] / 2 * k + max(0.8, (th["d"] - th["d1"]) / 2 * k)
        (u0, v0), (u1, v1) = tr([th["t"][0]])[0], tr([th["t"][1]])[0]
        for sgn in (1, -1):
            p_ = (u0 + sgn * px * off, v0 + sgn * py * off); q_ = (u1 + sgn * px * off, v1 + sgn * py * off)
            sh.line(p_[0], p_[1], q_[0], q_[1], T)
        if th.get("end") is not None:
            (ue, ve) = tr([th["end"]])[0]
            sh.line(ue + px * off, ve + py * off, ue - px * off, ve - py * off, S)
        nt += 1
    return na, nt


SEAM_TOL = 0.02


def surface_key(f):
    rd = lambda v, nd=3: tuple(round(x, nd) + 0.0 for x in v)
    k = f.get("surf")
    try:
        if k == "Plane":
            n = f["normal"]; c = f["c"]
            sg = 1 if next(x for x in n if abs(x) > 1e-6) > 0 else -1
            n = [sg * x for x in n]
            return ("Plane", rd(n, 4), round(sum(a_ * b_ for a_, b_ in zip(n, c)), 3) + 0.0)
        if k in ("Cylinder", "Cone", "Sphere", "Toroid"):
            ax = f.get("axis") or [0, 0, 0]
            sg = 1 if next((x for x in ax if abs(x) > 1e-6), 1) > 0 else -1
            ax = [sg * x for x in ax]
            if k == "Cone":
                pt = f.get("apex")
                if pt is None or f.get("semi_angle") is None: return None
                return (k, rd(ax, 4), rd(pt), round(abs(f["semi_angle"]), 2) + 0.0)
            pt = f.get("center")
            if pt is None or f.get("r") is None: return None
            if k == "Cylinder":
                t_ = sum(a_ * b_ for a_, b_ in zip(pt, ax))
                pt = [p_ - t_ * a_ for p_, a_ in zip(pt, ax)]
            return (k, rd(ax, 4) if k != "Sphere" else (), rd(pt), round(f["r"], 3) + 0.0, round(f.get("r2") or 0.0, 3) + 0.0)
    except (KeyError, TypeError, StopIteration):
        return None
    return None


def seam_boxes(faces, tol=SEAM_TOL):
    by = {}
    for f in faces:
        k = surface_key(f)
        if k is not None and f.get("bb_main") and f.get("z"): by.setdefault(k, []).append(f)
    out = []
    for k, fs in by.items():
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                A = (a["bb_main"][0], a["bb_main"][1], min(a["z"]), a["bb_main"][2], a["bb_main"][3], max(a["z"]))
                B = (b["bb_main"][0], b["bb_main"][1], min(b["z"]), b["bb_main"][2], b["bb_main"][3], max(b["z"]))
                lo = [max(A[j], B[j]) for j in range(3)]; hi = [min(A[j + 3], B[j + 3]) for j in range(3)]
                if all(lo[j] <= hi[j] + tol for j in range(3)):
                    out.append(tuple(lo) + tuple(hi))
    return out


def box_in_view(bx, main, r_v, u_v):
    xs, ys = [], []
    for a_ in (bx[0], bx[3]):
        for b_ in (bx[1], bx[4]):
            for c_ in (bx[2], bx[5]):
                g = [a_ * main[0][i] + b_ * main[1][i] + c_ * main[2][i] for i in range(3)]
                xs.append(dot(g, r_v)); ys.append(dot(g, u_v))
    return min(xs), min(ys), max(xs), max(ys)


def _join_segments(segs, tol=1e-4):
    key = lambda p: (round(p[0] / tol), round(p[1] / tol))
    ends = {}
    for i, (a, b) in enumerate(segs):
        ends.setdefault(key(a), []).append(i); ends.setdefault(key(b), []).append(i)
    used = [False] * len(segs); out = []
    for i in range(len(segs)):
        if used[i]: continue
        used[i] = True
        pl = [tuple(segs[i][0]), tuple(segs[i][1])]
        for side in (1, 0):
            while True:
                end = pl[-1] if side else pl[0]
                nxt = next((j for j in ends.get(key(end), ()) if not used[j]), None)
                if nxt is None: break
                used[nxt] = True
                a, b = segs[nxt]
                q = tuple(b) if key(a) == key(end) else tuple(a)
                if side: pl.append(q)
                else: pl.insert(0, q)
        out.append([list(q) for q in pl])
    return out


_SECTION_CACHE = {}


def _in_loops(loops, q):
    ins = False
    for (x0, y0, x1, y1), pl in loops:
        if x0 <= q[0] <= x1 and y0 <= q[1] <= y1 and _inside(pl, q): ins = not ins
    return ins


def slab_plan_section(C, z, main, name):
    ck = (id(C), round(z, 4), name)
    if ck in _SECTION_CACHE and _SECTION_CACHE[ck][0] is C: return _SECTION_CACHE[ck][1]
    res = _slab_plan_section(C, z, main, name)
    _SECTION_CACHE[ck] = (C, res)
    return res


def slab_rear_view(C, sign_r=-1):
    ck = (id(C), "rear", sign_r)
    if ck in _SECTION_CACHE and _SECTION_CACHE[ck][0] is C: return _SECTION_CACHE[ck][1]
    from .eskd_fulldim import loop_points
    slabs = sorted(C.get("slabs", []), key=lambda s: s["z0"])
    if not slabs: return None
    prep = []
    for s in slabs:
        lp = []
        for l in s["loops"]:
            pl = [tuple(q) for q in loop_points(l["segs"], 6.0)]
            if len(pl) >= 3 and math.hypot(pl[0][0] - pl[-1][0], pl[0][1] - pl[-1][1]) < 1e-6: pl = pl[:-1]
            if len(pl) < 3: continue
            xs = [q[0] for q in pl]; ys = [q[1] for q in pl]
            lp.append(((min(xs) - 1e-6, min(ys) - 1e-6, max(xs) + 1e-6, max(ys) + 1e-6), pl))
        prep.append((s, lp))

    def low(q):
        for s, lp in prep:
            if _in_loops(lp, q): return s["z0"]
        return None
    segs, done = [], set()
    for s, lp in prep:
        for bb_, pl in lp:
            n = len(pl)
            for i in range(n):
                a, b = pl[i], pl[(i + 1) % n]
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L < 1e-6: continue
                k_ = tuple(sorted(((round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3)))))
                if k_ in done: continue
                done.add(k_)
                m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                nx, ny = -(b[1] - a[1]) / L * 0.02, (b[0] - a[0]) / L * 0.02
                h1, h2 = low((m[0] + nx, m[1] + ny)), low((m[0] - nx, m[1] - ny))
                if h1 is None and h2 is None: continue
                if h1 is None or h2 is None or abs(h1 - h2) > 1e-6:
                    segs.append(((sign_r * a[0], a[1]), (sign_r * b[0], b[1])))
    seen, uniq = set(), []
    for a, b in segs:
        k_ = tuple(sorted(((round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3)))))
        if k_ in seen: continue
        seen.add(k_); uniq.append((a, b))
    vh = _join_segments(uniq)
    if not vh: return None
    xs = [q[0] for pl in vh for q in pl]; ys = [q[1] for pl in vh for q in pl]
    res = {"bb": [min(xs), min(ys), max(xs), max(ys)], "vh": vh, "vo": [], "vs": [], "hh": [], "ho": [], "synthetic": "rear"}
    _SECTION_CACHE[ck] = (C, res)
    return res


def _slab_plan_section(C, z, main, name):
    from .eskd_fulldim import loop_points
    slabs = sorted(C.get("slabs", []), key=lambda s: s["z0"])
    cut = next((s for s in slabs if s["z0"] + 1e-6 < z < s["z1"] - 1e-6), None)
    if not cut: return None

    def prep(s):
        out = []
        for l in s["loops"]:
            pl = [tuple(q) for q in loop_points(l["segs"])]
            if len(pl) >= 3 and math.hypot(pl[0][0] - pl[-1][0], pl[0][1] - pl[-1][1]) < 1e-6: pl = pl[:-1]
            if len(pl) < 3: continue
            xs = [q[0] for q in pl]; ys = [q[1] for q in pl]
            out.append(((min(xs) - 1e-6, min(ys) - 1e-6, max(xs) + 1e-6, max(ys) + 1e-6), pl))
        return out

    below = [(s, prep(s)) for s in slabs if s["z0"] < z - 1e-6]
    hatch = [list(map(list, pl)) for bb_, pl in prep(cut)]
    if not hatch: return None

    def height(q):
        h = None
        for s, lp in below:
            if _in_loops(lp, q):
                v = min(s["z1"], z)
                if h is None or v > h: h = v
        return h
    vh = []
    cutl = prep(cut)
    for s, lp in below:
        for bb_, pl in lp:
            n = len(pl)
            for i in range(n):
                a, b = pl[i], pl[(i + 1) % n]
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L < 1e-6: continue
                m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                if _in_loops(cutl, m): continue
                nx, ny = -(b[1] - a[1]) / L * 0.02, (b[0] - a[0]) / L * 0.02
                h1, h2 = height((m[0] + nx, m[1] + ny)), height((m[0] - nx, m[1] - ny))
                if h1 != h2 and not (h1 is not None and h2 is not None and abs(h1 - h2) < 1e-6):
                    vh.append([list(a), list(b)])

    vh = _join_segments(vh)
    xs = [q[0] for pl in hatch + vh for q in pl]; ys = [q[1] for pl in hatch + vh for q in pl]
    bb = [min(xs), min(ys), max(xs), max(ys)]
    cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
    p3 = [cx * main[0][i] + cy * main[1][i] + z * main[2][i] for i in range(3)]
    pieces = sum(1 for l in cut["loops"] if l.get("hole") is None and not l.get("inner"))
    return {"plane": [p3, list(main[2])], "frame": [list(main[0]), list(main[1]), list(main[2])], "vh": vh,
            "hatch": hatch, "bb": bb, "auto": "plan", "z": z, "name": name, "pieces": pieces}


CREASE_DEG = 20.0


def _split_loops(loops, nd=6):
    out = []
    for pl in loops:
        ring = [tuple(q) for q in pl]
        if len(ring) > 1 and ring[0] == ring[-1]: ring = ring[:-1]
        stack = [ring]
        while stack:
            r_ = stack.pop()
            seen = {}
            for i, q in enumerate(r_):
                k_ = (round(q[0], nd), round(q[1], nd))
                if k_ in seen:
                    j = seen[k_]
                    stack.append(r_[j:i]); stack.append(r_[:j] + r_[i:])
                    break
                seen[k_] = i
            else:
                if len(r_) >= 3: out.append([list(q) for q in r_])
    return out


def slab_cut_section(C, holes, main, frame, off, name="cut"):
    ck = (id(C), "cut", name, round(off, 4), tuple(round(x, 6) for x in frame[2]))
    if ck in _SECTION_CACHE and _SECTION_CACHE[ck][0] is C: return _SECTION_CACHE[ck][1]
    res = _slab_cut_section(C, holes, main, frame, off, name)
    _SECTION_CACHE[ck] = (C, res)
    return res


def _slab_cut_section(C, holes, main, frame, off, name):
    from .eskd_fulldim import loop_points
    R, U, T = main
    r, u, t = frame
    slabs = sorted(C.get("slabs", []), key=lambda s: s["z0"])
    if not slabs or abs(dot(t, T)) > 1e-6: return None
    n2 = (dot(t, R), dot(t, U)); Ln = math.hypot(*n2)
    if Ln < 1e-9: return None
    n2 = (n2[0] / Ln, n2[1] / Ln)
    iz = 0 if abs(abs(dot(r, T)) - 1) < 1e-6 else (1 if abs(abs(dot(u, T)) - 1) < 1e-6 else None)
    if iz is None: return None
    io = 1 - iz; sz = 1.0 if dot(frame[iz], T) > 0 else -1.0
    e2 = (dot(frame[io], R), dot(frame[io], U))
    S_ = lambda P: e2[0] * P[0] + e2[1] * P[1]
    W_ = lambda P: off - (n2[0] * P[0] + n2[1] * P[1])

    def img(s, z):
        q = [0.0, 0.0]; q[io] = s; q[iz] = sz * z
        return q

    prep = []
    for sl in slabs:
        polys = []
        for l in sl["loops"]:
            pl = [tuple(q) for q in loop_points(l["segs"], 6.0)]
            if len(pl) >= 3 and math.hypot(pl[0][0] - pl[-1][0], pl[0][1] - pl[-1][1]) < 1e-6: pl = pl[:-1]
            if len(pl) >= 3: polys.append([(S_(q), W_(q)) for q in pl])
        edges = []
        for pl in polys:
            for i in range(len(pl)):
                edges.append((pl[i], pl[(i + 1) % len(pl)]))
        ss = [q[0] for pl in polys for q in pl]
        prep.append({"z0": sl["z0"], "z1": sl["z1"], "edges": edges, "bps": sorted(set(round(x, 6) for x in ss))})
    allS = [x for p_ in prep for x in p_["bps"]]
    if not allS: return None
    s_lo, s_hi = min(allS), max(allS)
    BW = 2.0
    for p_ in prep:
        bk = {}
        for e in p_["edges"]:
            lo, hi = sorted((e[0][0], e[1][0]))
            for i in range(int((lo - s_lo) // BW), int((hi - s_lo) // BW) + 1): bk.setdefault(i, []).append(e)
        p_["bk"] = bk

    def hits(p_, s):
        cr = []
        for a, b in p_["bk"].get(int((s - s_lo) // BW), ()):
            if (a[0] > s) != (b[0] > s):
                cr.append((a[1] + (s - a[0]) * (b[1] - a[1]) / (b[0] - a[0]), (a, b)))
        cr.sort(key=lambda x: x[0])
        for i in range(0, len(cr) - 1, 2):
            w0, w1 = cr[i][0], cr[i + 1][0]
            if w1 <= 1e-9: continue
            if w0 <= 1e-9: return 0.0, None
            return w0, cr[i][1]
        return None, None

    def w_at(e, s):
        a, b = e
        return a[1] + (s - a[0]) * (b[1] - a[1]) / (b[0] - a[0])

    def ang(e):
        a, b = e
        return math.atan2(b[1] - a[1], b[0] - a[0])

    def differ(A, B, s):
        (wa, ea), (wb, eb) = A, B
        if wa == 0.0 or wb == 0.0: return False
        if wa is None and wb is None: return False
        if wa is None or wb is None: return True
        la, lb = w_at(ea, s), w_at(eb, s)
        if abs(la - lb) > 1e-3: return True
        if ea is eb: return False
        d = abs(ang(ea) - ang(eb)) % math.pi
        return min(d, math.pi - d) > math.radians(CREASE_DEG)
    segs = []

    for p_ in prep:
        bps = p_["bps"]
        res = [hits(p_, (bps[i] + bps[i + 1]) / 2) for i in range(len(bps) - 1)]
        for i, sb in enumerate(bps):
            L_ = res[i - 1] if i > 0 else (None, None)
            R_ = res[i] if i < len(res) else (None, None)
            if differ(L_, R_, sb): segs.append((img(sb, p_["z0"]), img(sb, p_["z1"])))

    def hline(A, B, z):
        bps = sorted(set((A["bps"] if A else []) + (B["bps"] if B else [])))
        for i in range(len(bps) - 1):
            m = (bps[i] + bps[i + 1]) / 2
            ra = hits(A, m) if A else (None, None); rb = hits(B, m) if B else (None, None)
            if differ(ra, rb, m): segs.append((img(bps[i], z), img(bps[i + 1], z)))
    hline(None, prep[0], prep[0]["z0"])
    for A, B in zip(prep, prep[1:]):
        if abs(A["z1"] - B["z0"]) > 1e-6:
            hline(A, None, A["z1"]); hline(None, B, B["z0"])
        else:
            hline(A, B, A["z1"])
    hline(prep[-1], None, prep[-1]["z1"])

    zT = lambda h, tt: dot(h["foot"], T) + tt * dot(h["a"], T)
    cuts, axes_in = [], 0
    for h in holes or []:
        if abs(abs(dot(h.get("a") or (0, 0, 0), T)) - 1) > 1e-6: continue
        P = (dot(h["foot"], R), dot(h["foot"], U)); hs, hd = S_(P), W_(P)
        prof = []
        for sg in h["segs"]:
            za, zb = zT(h, sg["t0"]), zT(h, sg["t1"])
            if sg["kind"] == "cyl": ra = rb = sg["d"] / 2
            else:
                en = dict((round(tt, 6), dd) for tt, dd in sg.get("ends", []))
                ra = en.get(round(sg["t0"], 6), 0.0) / 2; rb = en.get(round(sg["t1"], 6), 0.0) / 2
            if za > zb: za, zb, ra, rb = zb, za, rb, ra
            hw = lambda rr: math.sqrt(rr * rr - hd * hd) if rr > abs(hd) else 0.0
            if max(ra, rb) <= abs(hd) + 1e-9: continue
            prof.append((za, zb, hs, hw(ra), hw(rb)))
        if prof:
            cuts.append(prof)
            if abs(hd) < 1e-3: axes_in += 1
            for (za, zb, hs_, wa, wb) in prof:
                for (za2, zb2, hs2, wa2, wb2) in prof:
                    if abs(zb - za2) < 1e-6:
                        small = min(wb, wa2)
                        if abs(wb - wa2) > 1e-3 and small > 1e-3:
                            segs.append((img(hs - small, zb), img(hs + small, zb)))

    def cut_iv(p_):
        cr = sorted(a[0] - a[1] * (b[0] - a[0]) / (b[1] - a[1]) for a, b in p_["edges"] if (a[1] > 0) != (b[1] > 0))
        return [(cr[i], cr[i + 1]) for i in range(0, len(cr) - 1, 2)]
    zs = sorted(set([round(p_["z0"], 6) for p_ in prep] + [round(p_["z1"], 6) for p_ in prep] +
                    [round(z_, 6) for prof in cuts for x in prof for z_ in x[:2]]))
    zs = [z_ for z_ in zs if prep[0]["z0"] - 1e-9 <= z_ <= prep[-1]["z1"] + 1e-9]
    civ = [cut_iv(p_) for p_ in prep]
    bands = []
    for za, zb in zip(zs, zs[1:]):
        if zb - za < 1e-6: continue
        zm = (za + zb) / 2
        k_ = next((i for i, p_ in enumerate(prep) if p_["z0"] - 1e-9 <= zm <= p_["z1"] + 1e-9), None)
        if k_ is None: bands.append((za, zb, [])); continue
        pieces = [((a, a), (b, b)) for a, b in civ[k_]]
        for prof in cuts:
            for (pa, pb, hs_, wa, wb) in prof:
                if not (pa - 1e-9 <= zm <= pb + 1e-9): continue
                f_ = lambda z_: wa + (wb - wa) * (z_ - pa) / (pb - pa) if pb - pa > 1e-12 else max(wa, wb)
                va, vb = f_(za), f_(zb)
                if (va + vb) / 2 <= 1e-9: continue
                lo = (hs_ - va, hs_ - vb); hi = (hs_ + va, hs_ + vb)
                new = []
                for L, Rr in pieces:
                    Lm, Rm, lom, him = (L[0] + L[1]) / 2, (Rr[0] + Rr[1]) / 2, (lo[0] + lo[1]) / 2, (hi[0] + hi[1]) / 2
                    if him <= Lm or lom >= Rm: new.append((L, Rr)); continue
                    if lom > Lm + 1e-9: new.append((L, lo))
                    if him < Rm - 1e-9: new.append((hi, Rr))
                pieces = new
        bands.append((za, zb, sorted(pieces, key=lambda x: x[0][0] + x[0][1])))
    bsegs = []
    for za, zb, pcs in bands:
        for L, Rr in pcs:
            bsegs.append(((L[0], za), (L[1], zb))); bsegs.append(((Rr[0], za), (Rr[1], zb)))

    def ivs_at(i, top):
        if i < 0 or i >= len(bands): return []
        za, zb, pcs = bands[i]
        j = 1 if top else 0
        return [(L[j], Rr[j]) for L, Rr in pcs]

    def symdiff(A, B):
        pts = sorted(set([x for iv in A + B for x in iv]))
        inA = lambda m: any(a < m < b for a, b in A); inB = lambda m: any(a < m < b for a, b in B)
        out = []
        for x0, x1 in zip(pts, pts[1:]):
            m = (x0 + x1) / 2
            if inA(m) != inB(m):
                if out and abs(out[-1][1] - x0) < 1e-9: out[-1] = (out[-1][0], x1)
                else: out.append((x0, x1))
        return out
    for i in range(len(bands) + 1):
        z_ = bands[i][0] if i < len(bands) else bands[-1][1]
        for x0, x1 in symdiff(ivs_at(i - 1, True), ivs_at(i, False)):
            bsegs.append(((x0, z_), (x1, z_)))
    bsegs = [(a, b) for a, b in bsegs if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6]
    loops = _split_loops([pl for pl in _join_segments(bsegs, tol=1e-5) if len(pl) >= 4
                          and math.hypot(pl[0][0] - pl[-1][0], pl[0][1] - pl[-1][1]) < 1e-4])
    if not loops: return None
    hatch = [[img(q[0], q[1]) for q in pl] for pl in loops]
    vh = _join_segments([(a, b) for a, b in segs if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6])
    pts = [q for pl in hatch + vh for q in pl]
    bb = [min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)]
    sm = (s_lo + s_hi) / 2; zm = (prep[0]["z0"] + prep[-1]["z1"]) / 2
    P = (sm * e2[0] + off * n2[0], sm * e2[1] + off * n2[1])
    p3 = [P[0] * R[i] + P[1] * U[i] + zm * T[i] for i in range(3)]
    return {"plane": [p3, list(t)], "frame": [list(r), list(u), list(t)], "vh": vh, "hatch": hatch, "bb": bb,
            "auto": "cut", "name": name, "pieces": len(hatch), "off": off, "holes_cut": len(cuts), "axes_in": axes_in}


class DrawingIncomplete(ContentRuleError):
    def __init__(self, report):
        errs = [str(e) for e in report.get("errors", [])]
        super().__init__("полнота определения элементов (completeness «raise»): %s" % (
            "; ".join(errs) or "отчёт без перечня ошибок"))
        self.report = report


RA_FORMS = ("auto", "removal_corner", "supply_corner")
_EDGE_ON_VIEWS = ("main", "below", "left", "above", "right")


def _coaxial(f, g, tol=1e-3):
    a, b = f["axis"], g["axis"]
    if abs(abs(dot(a, b)) - 1) > 1e-6: return False
    d = [g["center"][i] - f["center"][i] for i in range(3)]
    off = dot(d, a)
    return math.sqrt(max(0.0, dot(d, d) - off * off)) < tol


def sheet_bends(faces, s):
    cyl = [f for f in faces if f.get("surf") == "Cylinder" and f.get("axis") and f.get("center") and f.get("r")
           and f.get("hole") is None]
    return [f for f in cyl if any(g is not f and _coaxial(f, g) and abs(abs(f["r"] - g["r"]) - s) < 1e-3 for g in cyl)]


def sheet_edge_contours(faces, planes, s, frames, views=_EDGE_ON_VIEWS):
    pid = set(id(f) for f in planes)
    bend = set(id(f) for f in sheet_bends(faces, s))
    edges = [f for f in faces if id(f) not in pid and id(f) not in bend and f.get("hole") is None]
    box = lambda f: ((f["bb_main"][0], f["bb_main"][2]), (f["bb_main"][1], f["bb_main"][3]), tuple(sorted(f["z"])))
    par = list(range(len(edges)))

    def root(i):
        while par[i] != i: par[i] = par[par[i]]; i = par[i]
        return i
    for i in range(len(edges)):
        for j in range(i + 1, len(edges)):
            fi, fj = edges[i], edges[j]
            if not (fi.get("bb_main") and fi.get("z") and fj.get("bb_main") and fj.get("z")): continue
            bi, bj = box(fi), box(fj)
            if all(min(bi[a][1], bj[a][1]) - max(bi[a][0], bj[a][0]) >= -0.01 for a in range(3)):
                par[root(i)] = root(j)
    comp = {}
    for i, f in enumerate(edges): comp.setdefault(root(i), []).append(f)

    def edge_on(f, t):
        if f.get("surf") == "Plane" and f.get("normal"): return abs(dot(f["normal"], t)) < 1e-6
        if f.get("surf") in ("Cylinder", "Cone") and f.get("axis"): return abs(abs(dot(f["axis"], t)) - 1) < 1e-6
        return False
    out = []
    for fs in comp.values():
        vn = next((v for v in views if v in frames and all(edge_on(f, frames[v][2]) for f in fs)), None)
        out.append({"faces": fs, "view": vn})
    out.sort(key=lambda c: -sum(f.get("area") or 0 for f in c["faces"]))
    return out


class PartDrawing:
    DEF = {"tt_infer": True, "tech_char": [], "tt_auto": True, "tt_gap": 15.0, "views": ["main", "below", "left"],
           "side_axes": "auto", "hidden": "auto", "sections": [], "hatch_step": 2.0, "bases": [], "level_base": "back", "max_levels": 8,
           "h7": (6.0,), "threads": True, "thread_class": "6H", "thread_l2": "assume", "pos_tol": {}, "pos_tol_mode": "tt",
           "pos_tol_bases": None, "pos_tol_mmc": False, "ra": "Ra 3,2", "ra_method": "none", "ra_other_signs": False, "ra_form": "auto",
           "mass_kg": None, "mass_mode": "auto", "formats": ["A4", "A3", "A2", "A1"], "max_scale": 5, "gap": 20.0,
           "mode": None, "after_coating": False, "hatch_material": None, "flat": None, "free_state": None,
           "feature_dims": True, "auto_sections": True, "auto_sections_max": 2, "completeness": "error",
           "readability": "error", "ordinate_min": None, "identical": True, "chain": True, "inside_dims": True,
           "ext_inside_max": 0.25, "iso": False, "geom_tol": [], "ra_faces": [], "dim_tol": {}, "back_view": "auto", "sheet_planes": True,
           "drop_empty_views": True, "hole_table_min": 5, "technology": None}
    FLAT_SLOTS = ["below", "extra", "right", "above"]

    def __init__(self, data, cfg):
        self.d = data; self.cfg = dict(cfg or {})
        self._export = data
        self.report = {"warnings": [], "notes": [], "tt": [], "unsupported": []}
        self._prepare_data()

    def _prepare_data(self):
        d = dict(self.d)
        holes = list(d.get("holes", []))
        keep = [h for h in holes if any(s_.get("kind") == "cyl" for s_ in h.get("segs", []))]
        if len(keep) != len(holes):
            self.report["notes"].append("стеки отверстий без цилиндра (фаски кромок вокруг оси): %d — не отверстия, "
                                        "фаски по edges_blends" % (len(holes) - len(keep)))
        d["holes"] = keep
        d["_holes_export"] = holes
        views = {}
        for vn, v in (d.get("views") or {}).items():
            pts = [q for key in ("vh", "vo", "vs", "hh", "ho") for pl in v.get(key, []) for q in pl]
            if pts and v.get("bb"):
                v = dict(v); bb = v["bb"]
                tight = [min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)]
                v["bb"] = [max(bb[0], tight[0]), max(bb[1], tight[1]), min(bb[2], tight[2]), min(bb[3], tight[3])]
            views[vn] = v
        d["views"] = views
        self._drop_seams(d)
        if self.c("mode") == "full": self._curves_to_geometry(d)
        self.d = d

    def _drop_seams(self, d):
        boxes = seam_boxes(d.get("faces") or [])
        if not boxes: return
        fr = d.get("frames") or {}
        main = fr.get("main")
        if not main: return
        out = {}
        for vn, v in list(d["views"].items()):
            if vn not in fr or not v.get("vs"): continue
            r_v, u_v = fr[vn][0], fr[vn][1]

            rects = [R for R in (box_in_view(bx, main, r_v, u_v) for bx in boxes)
                     if min(R[2] - R[0], R[3] - R[1]) <= 2 * SEAM_TOL + 1e-9]
            if not rects: continue
            keep, gone = [], 0
            for pl in v["vs"]:
                if any(all(R[0] - SEAM_TOL <= q[0] <= R[2] + SEAM_TOL and R[1] - SEAM_TOL <= q[1] <= R[3] + SEAM_TOL
                           for q in pl) for R in rects):
                    gone += 1
                else:
                    keep.append(pl)
            if gone:
                d["views"][vn] = dict(v, vs=keep)
                out[vn] = gone
        if out:
            self.report["seams"] = out
            self.report["notes"].append("швы граней одной поверхности не начерчены (ГОСТ 2.303 табл. 1): " + ", ".join(
                "%s — %d" % (VIEW_NAME.get(k_, k_), n_) for k_, n_ in out.items()))

    def _curves_to_geometry(self, d):
        C = d.get("contours")
        if not isinstance(C, dict) or "error" in C: return
        conv, worst = [], 0.0
        feats = []
        for f in C.get("features", []):
            segs = []
            for s_ in f["segs"]:
                pts = s_.get("pts") or []
                if s_["type"] == "curve" and len(pts) >= 5:
                    p0, p1 = s_["p"]
                    L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                    dl = max(abs((q[0] - p0[0]) * (p1[1] - p0[1]) - (q[1] - p0[1]) * (p1[0] - p0[0])) / L for q in pts) if L > 1e-9 else 1e9
                    fc = _fit_circle(pts)
                    if dl <= SPLINE_FIT:
                        segs.append({"type": "line", "p": [list(p0), list(p1)], "from_spline": True})
                        conv.append((f, s_)); worst = max(worst, dl); continue
                    if fc and fc[3] <= SPLINE_FIT:
                        cx, cy, R = fc[0], fc[1], fc[2]
                        a0 = math.degrees(math.atan2(p0[1] - cy, p0[0] - cx)); a1 = math.degrees(math.atan2(p1[1] - cy, p1[0] - cx))
                        pm = pts[len(pts) // 2]
                        cr = (pm[0] - p0[0]) * (p1[1] - pm[1]) - (pm[1] - p0[1]) * (p1[0] - pm[0])
                        sweep = (a1 - a0) % 360 if cr > 0 else -((a0 - a1) % 360)
                        segs.append({"type": "arc", "p": [list(p0), list(p1)], "c": [cx, cy], "r": R, "a0": a0, "a1": a1,
                                     "sweep": sweep, "from_spline": True})
                        conv.append((f, s_)); worst = max(worst, fc[3]); continue
                segs.append(s_)
            feats.append(dict(f, segs=segs))
        if not conv: return
        boxes = []
        for f, s_ in conv:
            xs = [q[0] for q in s_["pts"]]; ys = [q[1] for q in s_["pts"]]
            boxes.append(((min(xs), min(ys), max(xs), max(ys)), (f["z0"], f["z1"])))
        same = lambda b, c: all(abs(b[j] - c[j]) < 0.01 for j in range(4))

        def explained(u):
            b = u.get("bb_main") or [0, 0, 0, 0]; z = u.get("z") or [0, 0]
            zs = [zz for bx, zz in boxes if same(bx, b)]
            if not zs: return False
            if u.get("kind") == "contour_curve": return any(zz[0] - 0.01 <= z[0] and z[1] <= zz[1] + 0.01 for zz in zs)
            if u.get("kind") == "surface":
                cov = sorted(zs)
                lo = z[0]
                for z0, z1 in cov:
                    if z0 <= lo + 0.01: lo = max(lo, z1)
                return lo >= z[1] - 0.01
            return False
        un = C.get("unsupported") or []

        C2 = dict(C, features=feats, unsupported=[dict(u, explained_by_arc=True) if explained(u) else u for u in un])
        d["contours"] = C2
        self.report["notes"].append("вариант full: %d сплайновых участков контуров совпадают с дугой / прямой в пределах "
                                    "%s мм (наибольшее отклонение %s мм) — в таблице координат как дуги и отрезки" % (
                                        len(conv), num(SPLINE_FIT, 3), num(worst, 4)))

    def c(self, key):
        return self.cfg.get(key, self.DEF.get(key))

    def warn(self, s):
        if s not in self.report["warnings"]: self.report["warnings"].append(s)

    def view_names(self):
        want = list(self.c("views"))
        if "main" not in want: want = ["main"] + want
        have = []
        for v in want:
            if v in self.d["views"] and v in self.d["frames"]: have.append(v)
            else: self.warn("вид «%s» запрошен, в экспорте нет views['%s'] — нужен экспорт этого вида" % (VIEW_NAME.get(v, v), v))
        return have

    def views(self):
        return {k: self.d["views"][k] for k in self.view_names()}

    def hidden(self, vn):
        h = self.cfg.get("hidden", "auto")
        main_legacy = "all" if self.cfg.get("hidden_main", False) else "none"
        if isinstance(h, dict):
            val = h[vn] if vn in h else (main_legacy if vn == "main" else "auto")
        else:
            val = main_legacy if vn == "main" else h
        if val is True: val = "all"
        elif val is False or val is None: val = "none"
        if val not in ("auto", "all", "none"):
            self.warn("cfg['hidden'] = %r для вида «%s»: допустимо 'auto', 'all', 'none' — принято 'auto'" % (val, VIEW_NAME.get(vn, vn)))
            val = "auto"
        return "" if val == "none" else val

    def _hole_bands(self, vn):
        fr = self.d["frames"]; t = fr[vn][2]
        shown = self.view_names()
        out = []
        for h in self.d.get("holes", []):
            a = h["a"]
            if abs(dot(a, t)) > 1e-6: continue
            if not any(abs(abs(dot(a, fr[w][2])) - 1) < 1e-6 for w in shown): continue
            rad = max([s.get("d", 0) / 2 for s in h["segs"]] + [dd / 2 for s in h["segs"] for tt, dd in s.get("ends", [])])
            a0 = [h["foot"][i] + a[i] * h["tmin"] for i in range(3)]
            a1 = [h["foot"][i] + a[i] * h["tmax"] for i in range(3)]
            out.append((self.project_pt(a0, vn), self.project_pt(a1, vn), rad))
        return out

    def _end_circles(self, vn):
        t = self.d["frames"][vn][2]
        out = []
        for h in self.d.get("holes", []):
            if abs(abs(dot(h["a"], t)) - 1) > 1e-6: continue
            rs = sorted(set([round(s.get("d", 0) / 2, 4) for s in h["segs"] if s.get("d")] +
                            [round(dd / 2, 4) for s in h["segs"] for tt, dd in s.get("ends", [])]))
            out.append((self.project_pt(h["foot"], vn), rs))
        return out

    @staticmethod
    def _on_circle(pl, ends, e=0.05):
        for (cx, cy), rs in ends:
            ds = [math.hypot(x - cx, y - cy) for x, y in pl]
            if any(all(abs(d - r) <= e for d in ds) for r in rs): return True
        return False

    @staticmethod
    def _in_band(pl, band, e=0.05):
        (x0, y0), (x1, y1), rad = band
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 1e-9: return False
        ux, uy = (x1 - x0) / L, (y1 - y0) / L
        for x, y in pl:
            s = (x - x0) * ux + (y - y0) * uy; d = -(x - x0) * uy + (y - y0) * ux
            if s < -e or s > L + e or abs(d) > rad + e: return False
        return True

    def _declutter(self, v, vn, k):
        cache = self.__dict__.setdefault("_dcache", {})
        key = (vn, round(k, 6))
        if key in cache: return cache[key]
        mode = self.hidden(vn)
        rep = {"mode": mode or "none", "export": sum(len(v.get(x, [])) for x in ("hh", "ho"))}
        if mode != "auto":
            out = dict(v)
            if not mode: out["hh"] = []; out["ho"] = []
            rep["drawn"] = rep["export"] if mode else 0
            if v.get("vs"):
                vis = [pl for x in ("vh", "vo") for pl in v.get(x, [])]
                _hk, tk, _st = declutter_lines(vis, [], v.get("vs", []), MIN_GAP / k, 1.0 / k)
                out["vs"] = tk
            cache[key] = out; self.report.setdefault("hidden_lines", {})[vn] = rep
            return out
        bands = self._hole_bands(vn)
        ends = self._end_circles(vn)

        is_hole_line = lambda pl: not self._on_circle(pl, ends) and any(self._in_band(pl, b) for b in bands)
        hid, n_hole = [], 0
        for pl in [pl for x in ("hh", "ho") for pl in v.get(x, [])]:
            if len(pl) < 2: continue
            if is_hole_line(pl): n_hole += 1; continue
            hid.append(pl)
        vis = [pl for x in ("vh", "vo") for pl in v.get(x, [])]
        hk, tk, st = declutter_lines(vis, hid, v.get("vs", []), MIN_GAP / k, 1.0 / k)

        n0 = len(hk); hk = [pl for pl in hk if not is_hole_line(pl)]; n_hole += n0 - len(hk)
        out = dict(v); out["hh"] = hk; out["ho"] = []; out["vs"] = tk
        rep.update({"holes_removed": n_hole, "coincident_removed_mm": round(st["hidden_removed_len"] * k, 1),
                    "thin_removed_mm": round(st["thin_removed_len"] * k, 1), "drawn": len(hk)})

        if len(hk) >= 10 and vn != "main":
            have = [n for n in (self.d.get("sections") or {}) if n not in [s.get("name") for s in self.c("sections") or []]]
            if have:
                rep["advice"] = ("вид «%s»: штриховых линий невидимого контура (карманы, уровни с обратной стороны) — %d; "
                                 "форму лучше показать разрезом: cfg['sections'] = [{'name': '%s'}] (ГОСТ 2.305 пп. 4.9, "
                                 "6.12, местный разрез)" % (VIEW_NAME.get(vn, vn), len(hk), have[0]))
        cache[key] = out; self.report.setdefault("hidden_lines", {})[vn] = rep
        return out

    def project_pt(self, p, vname):
        r, u, t = self.d["frames"][vname]
        return dot(p, r), dot(p, u)

    def _view_origin(self, vn):
        bb = self.d["views"][vn]["bb"]; fr = self.d["frames"]
        am = _ax_map(fr[vn], fr["main"]); b3 = self._bases3()
        o, sg_ = [bb[0], bb[1]], [1, 1]
        for av in (0, 1):
            if am[av] is None or b3[am[av][0]] is None: continue
            ib = am[av][1] * b3[am[av][0]]
            if abs(ib - bb[av + 2]) < abs(ib - bb[av]) - 1e-6: o[av], sg_[av] = bb[av + 2], -1
        return o[0], o[1], sg_[0], sg_[1]

    def hole_groups(self):
        fr = self.d["frames"]

        tm_ = fr["main"][2]
        vns1 = self.view_names()
        vns = vns1 + [vn for xs in getattr(self, "_x_sheets", []) for vn in xs["views"]
                                   if vn in fr and abs(abs(dot(fr[vn][2], tm_)) - 1) < 1e-6]
        groups = {}
        h7 = tuple(self.c("h7"))
        for h0 in self.d.get("holes", []):
            for h in split_stack(h0):
                rec = hole_record(h, h7, self.cfg, threaded_ok=self.c("threads"))
                if not rec: continue
                for w in rec["warn"]: self.warn(w)
                a = h["a"]
                cand = [vn for vn in vns1 if abs(abs(dot(a, fr[vn][2])) - 1) < 1e-6]
                out_e = -1 if rec["entry0"] else 1
                face = next((vn for vn in cand if dot(a, fr[vn][2]) * out_e > 0), None)
                if face is None and cand and rec["through"] and abs(rec["d_te"] - rec["d_tf"]) < 1e-3:
                    face = cand[0]
                if face is None:
                    face = next((vn for vn in vns if vn not in vns1 and abs(abs(dot(a, fr[vn][2])) - 1) < 1e-6
                                 and dot(a, fr[vn][2]) * out_e > 0), None)
                vname = face or (cand[0] if cand else None)
                back = vname is not None and face is None
                key = (rec["txt"], vname, back)
                g = groups.setdefault(key, {"txt": rec["txt"], "type": rec["type"], "view": vname, "back": back,
                                            "hidden": back and not rec["through"], "holes": []})
                g["holes"].append((h, rec))
        items = sorted(groups.values(), key=lambda g: (-len(g["holes"]), g["txt"], g["view"] or ""))
        n = 1
        for gi, g in enumerate(items, 1):
            g["index"] = gi
            vn = g["view"]
            pts = []
            for h, rec in g["holes"]:
                if vn:
                    ox, oy, sx_, sy_ = self._view_origin(vn)
                    x, y = self.project_pt(h["foot"], vn)
                    pts.append((round(sx_ * (x - ox), 2), round(sy_ * (y - oy), 2), h, rec))
                else:
                    pts.append((None, None, h, rec))
            pts.sort(key=lambda q: ((-(q[1] or 0)), q[0] or 0))
            g["pts"] = pts
            g["nums"] = list(range(n, n + len(pts))); n += len(pts)
            g["label"] = _ranges(g["nums"])
            g["letter"] = None
            if vn is None:
                self.warn("отверстия %s (%s): ось не перпендикулярна ни одному из показанных видов — координаты не "
                          "даны, нужен дополнительный вид или разрез" % (g["label"], g["txt"]))
            if g["txt"] == SEE_SECTION:
                self.warn("отверстия %s: запись «см. разрез» — разрез через их ось нужен на чертеже (cfg['sections'] "
                          "и data['sections'] экспорта)" % g["label"])
        return items

    def _pos_tol_value(self, g):
        pt = self.c("pos_tol") or {}
        for key in (g["index"], str(g["index"]), g["txt"]):
            if key in pt: return pt[key]
        t = g["txt"]
        if "H7" in t: return "Ø0,05"
        if t.startswith("M"): return "Ø0,2"
        return "Ø0,3"

    def _assign_letters(self, secs, bases):
        used = set(x.get("letter") for x in list(secs) + list(bases) if x.get("letter"))
        it = (L for L in LETTERS if L not in used)
        for x in list(secs) + list(bases):
            if not x.get("letter"):
                try:
                    x["letter"] = next(it)
                except StopIteration:
                    raise ContentRuleError(
                        "буквенных обозначений не хватает: виды дополнительных листов, разрезы и базы требуют больше %d "
                        "букв алфавита чертежа (ГОСТ Р 2.316, п. 5.9: один алфавит без повторений) — уменьшите число "
                        "дополнительных листов, разрезов (в том числе автоматических, auto_sections_max) или баз"
                        % len(LETTERS))
        allL = [x["letter"] for x in list(secs) + list(bases)]
        if len(set(allL)) != len(allL): self.warn("буквенные обозначения повторяются: %s" % allL)
        return allL

    def _levels(self):
        t = self.d["frames"]["main"][2]
        holes = self.d.get("holes", [])
        feats = []
        for h in holes:
            bounds = set()
            for s in h["segs"]:
                bounds.add(round(s["t0"], 2)); bounds.add(round(s["t1"], 2))
            feats.append((h, bounds, max([s.get("d", 0) for s in h["segs"]] + [dd for s in h["segs"] for tt, dd in s.get("ends", [])]) / 2))
        keep = {}
        for L in self.d.get("levels", []):
            if abs(abs(dot(L["n"], t)) - 1) > 1e-6 or L["area"] <= 4: continue
            lv = round(dot(L["c"], t), 3)
            is_hole = False
            for h, bounds, r in feats:
                if abs(abs(dot(h["a"], t)) - 1) > 1e-6: continue
                c = L["c"]; f = h["foot"]
                d = [c[i] - f[i] for i in range(3)]
                along = dot(d, h["a"])
                perp = math.sqrt(max(0, dot(d, d) - along * along))
                tt = round(dot(c, h["a"]) - dot(f, h["a"]) + 0, 2)
                if perp < r + 0.1 and L["area"] <= math.pi * r * r * 1.05 and any(abs(tt - b) < 0.02 for b in bounds):
                    is_hole = True; break
            keep[lv] = keep.get(lv, False) or not is_hole

        bb = self.d.get("bb")
        C_ = self.d.get("contours") or {}
        if C_.get("slabs"):
            ex = [C_["zmin"], C_["zmax"]]
        elif bb:
            ex = [dot((bb[i], bb[j], bb[l]), t) for i in (0, 3) for j in (1, 4) for l in (2, 5)]
        else:
            ex = None
        if ex:
            for v in (round(min(ex), 3), round(max(ex), 3)):
                near = [q for q, ok in keep.items() if ok and abs(v - q) < 1.0]
                if not near: keep[v] = True
                elif min(abs(v - q) for q in near) > 0.05:
                    self.warn("крайняя точка детали вдоль оси взгляда главного вида (%s) не лежит на плоской грани: "
                              "%s мм от уровня %s — размер дан до плоской грани, выступ проверить по модели"
                              % (num(v, 3), num(min(abs(v - q) for q in near), 3), num(min(near, key=lambda q: abs(v - q)), 3)))
        ls = sorted(v for v, ok in keep.items() if ok)
        out = []
        for v in ls:
            if not out or abs(v - out[-1]) > 0.05: out.append(v)
        return out

    def _own_extent(self, el, r_):
        ax = r_["axis"]
        if ax not in (0, 1): return None
        o = 1 - ax
        if r_["what"] == "кромка" and len(r_.get("pts") or ()) == 2 and el.get("z"):
            p0, p1 = r_["pts"]
            return {o: tuple(sorted((p0[o], p1[o]))), 2: tuple(sorted(el["z"]))}
        if str(el.get("feature", "")).startswith("L") and el.get("kind") == "level":
            try:
                L = self.d.get("levels", [])[int(el["feature"][1:]) - 1]
            except (ValueError, IndexError):
                return None
            for f in self.d.get("faces") or []:
                c = f.get("c")
                if not c or not f.get("bb_main") or not f.get("z") or f.get("surf") != "Plane": continue
                if all(abs(c[i] - L["c"][i]) < 1e-3 for i in range(3)):
                    bm = f["bb_main"]
                    return {o: (bm[o], bm[o + 2]), 2: tuple(sorted(f["z"]))}
        return None

    def _own_range(self, g, frame, el, r_, v, av, sg):
        ext = self._own_extent(el, r_)
        if not ext: return None
        am = _ax_map(frame, self.d["frames"]["main"])
        o = 1 - av
        if am[o] is None or am[o][0] not in ext: return None
        axo, sgo = am[o]
        lo, hi = sorted((sgo * ext[axo][0], sgo * ext[axo][1]))
        need = min(0.3, max(0.0, hi - lo) * 0.5)
        for a, b in self._vis_line(g, av, sg * v):
            s0, s1 = sorted((a[o], b[o]))
            if min(s1, hi) - max(s0, lo) >= need - 1e-9 and min(s1, hi) >= max(s0, lo): return (lo, hi)
        return False

    def _hole_circle_keys(self):
        if "_hck" not in self.__dict__:
            fr = self.d["frames"]["main"]; hc = set()
            for h in self.d.get("holes", []):
                if abs(abs(dot(h["a"], fr[2])) - 1) > 1e-6: continue
                c2 = (dot(h["foot"], fr[0]), dot(h["foot"], fr[1]))
                for r in set([s_.get("d", 0) / 2 for s_ in h["segs"]] + [dd / 2 for s_ in h["segs"] for tt, dd in s_.get("ends", [])]):
                    if r > 0: hc.add((KEY(c2[0]), KEY(c2[1]), KEY(r)))
            self._hck = hc
        return self._hck

    def _own_point_seen(self, g, frame, el, p, d=0.6):
        segs = el.get("segs") or []
        am = _ax_map(frame, self.d["frames"]["main"])
        tried = False
        for s_ in segs:
            cands = []
            if s_["type"] == "line":
                (x0, y0), (x1, y1) = s_["p"]
                L_ = math.hypot(x1 - x0, y1 - y0)
                if L_ < 1e-9 or _pt_seg_dist(p, (x0, y0), (x1, y1)) > 1e-3: continue
                ux, uy = (x1 - x0) / L_, (y1 - y0) / L_
                tt = (p[0] - x0) * ux + (p[1] - y0) * uy
                dd = min(d, L_ / 3)
                for t_ in (tt - dd, tt + dd):
                    if 1e-6 < t_ < L_ - 1e-6: cands.append(((x0 + ux * t_, y0 + uy * t_), (ux, uy)))
            elif s_["type"] in ("arc", "circle"):
                c, r = s_["c"], s_["r"]
                if r < 1e-6 or abs(math.hypot(p[0] - c[0], p[1] - c[1]) - r) > 1e-3: continue
                if (KEY(c[0]), KEY(c[1]), KEY(r)) in self._hole_circle_keys(): continue
                a0 = math.atan2(p[1] - c[1], p[0] - c[0])
                for da in (-min(d, r) / r, min(d, r) / r):
                    a_ = a0 + da
                    q = (c[0] + r * math.cos(a_), c[1] + r * math.sin(a_))
                    if s_["type"] == "arc" and not _on_arc(s_, q): continue
                    cands.append((q, (-math.sin(a_), math.cos(a_))))
            for q, (ux, uy) in cands:
                tried = True
                qi = self._img_pt(frame, q)
                di = [0.0, 0.0]
                for i_ in (0, 1):
                    if am[i_] is not None and am[i_][0] in (0, 1): di[i_] = am[i_][1] * (ux, uy)[am[i_][0]]
                for a, b in g.segs:
                    dx, dy = b[0] - a[0], b[1] - a[1]; Ls = math.hypot(dx, dy)
                    if Ls < 1e-9 or _pt_seg_dist(qi, a, b) > 0.05: continue
                    if abs(dx * di[1] - dy * di[0]) / Ls <= math.sin(math.radians(15)): return True
        return not tried

    def _level_seen(self, key, L):
        if str(key).startswith("sec:") or key == "main": return True
        g = self.VG.get(key) if hasattr(self, "VG") else None
        av, val = self._lv_axis(key, L)
        if g is None or val is None: return True
        ln_ = lambda S_: sum(math.hypot(b_[0] - a_[0], b_[1] - a_[1]) for a_, b_ in S_)
        return ln_(g.on_line(av, val)) >= ln_(g.on_line(av, val, hidden=True))

    def _lv_axis(self, vt, L):
        fr = getattr(self, "_frames_img", None) or self.d["frames"]; tm = self.d["frames"]["main"][2]
        cu, cr = dot(tm, fr[vt][1]), dot(tm, fr[vt][0])
        if abs(abs(cu) - 1) < 1e-6: return 1, L * cu
        if abs(abs(cr) - 1) < 1e-6: return 0, L * cr
        return 0, None

    def _level_text(self, L, base, other):
        return num(abs(L - base))

    def _plan(self, V, groups, secs, bases):
        fr = self.d["frames"]

        kp = self.cfg.get("min_scale") or 1.0
        VG = {vn: _VG(self._declutter(V[vn], vn, kp)) for vn in V}
        self.VG = VG
        m = {vn: {"l": 2, "r": 2, "t": 2, "b": 2} for vn in V}
        for s in secs: m[s["key"]] = {"l": 2, "r": 2, "t": 12, "b": 2}
        plan = {"dims": [], "chain": [], "bases": [], "coord": set()}
        self._chain_failed = []

        shift = {}
        for b in bases:
            pb = self._base_place(b, V, VG)
            if not pb: continue
            plan["bases"].append(pb)

            m[pb["view"]][pb["side"]] += 21
            shift[(pb["view"], pb["side"])] = 21

        plan["marks"] = []
        for mk in self._face_marks(bases):
            if mk.get("hole"):
                vn_, c_, r_ = mk["hole"]
                if vn_ in V:
                    plan["marks"].append({"view": vn_, "p": (c_[0] + r_ * 0.7071, c_[1] + r_ * 0.7071), "ang": 45,
                                          "side": "r", "letter": None, "hole": (c_, r_), "mark": mk})
                else:
                    self.warn("%s %s: отверстие не видно на изображениях листа — знак не нанесён" % (mk["what"], mk["face"]))
                continue
            if mk.get("planes") is not None:
                pb, grow_ = None, None
                for f_ in mk["planes"]:
                    q_ = self._plane_place(f_, V, VG, mk["views"])
                    if not q_: continue
                    g_ = max(0.0, 7.0 + (mk["wh"][0] if q_["side"] in ("l", "r") else mk["wh"][1]) + 4.0
                             - shift.get((q_["view"], q_["side"]), 0))
                    if grow_ is None or g_ < grow_ - 1e-6: pb, grow_ = q_, g_
            elif mk.get("plane"):
                pb = self._plane_place(mk["plane"], V, VG)
            else:
                pb = self._base_place({"face": mk["face"], "letter": None, **({"view": mk["view"]} if mk.get("view") else {})}, V, VG)
            if not pb:
                self.warn("%s грани «%s»: грань не видна ребром ни на одном виде — не нанесено" % (mk["what"], mk["face"])
                          if not mk.get("contour") else "%s «%s»: контур не виден замкнутым ни на одном виде листа — знак "
                          "«по контуру» не нанесён (ГОСТ 2.309-73 п. 2.12)" % (mk["what"], mk["face"]))
                continue
            pb["mark"] = mk
            plan["marks"].append(pb)
            ext = 7.0 + (mk["wh"][0] if pb["side"] in ("l", "r") else mk["wh"][1]) + 4.0
            if shift.get((pb["view"], pb["side"]), 0) < ext:
                m[pb["view"]][pb["side"]] += ext - shift.get((pb["view"], pb["side"]), 0)
                shift[(pb["view"], pb["side"])] = ext

        for sd in self._full_trace_sides():
            shift[("main", sd)] = shift.get(("main", sd), 0) + 6

        bm = V["main"]["bb"]; g = VG["main"]
        pL = g.ext_point(0, bm[0], True); pR = g.ext_point(0, bm[2], True)
        off_t = 10 + shift.get(("main", "t"), 0)
        if pL and pR:
            plan["dims"].append({"view": "main", "p1": pL, "p2": pR, "h": True, "pos": bm[3], "off": off_t,
                                 "txt": num(pR[0] - pL[0]), "side": "t", "span": abs(pR[0] - pL[0]),
                                 "def": (0, pL[0], pR[0])})
        pB = g.ext_point(1, bm[1], False); pT = g.ext_point(1, bm[3], False)
        off_l = 10 + shift.get(("main", "l"), 0)
        if pB and pT:
            plan["dims"].append({"view": "main", "p1": pB, "p2": pT, "h": False, "pos": bm[0], "off": off_l,
                                 "txt": num(pT[1] - pB[1]), "side": "l", "span": abs(pT[1] - pB[1]),
                                 "def": (1, pB[1], pT[1])})
        m["main"]["t"] = max(m["main"]["t"], off_t + 6); m["main"]["l"] = max(m["main"]["l"], off_l + 6)

        tm = fr["main"][2]
        lv = self._levels()
        side_views = [v for v in ("below", "left", "above", "right") if v in V]

        for s in secs:
            sd_ = s["data"]
            VG[s["key"]] = _VG({"bb": s["bb"], "vh": list(sd_.get("vh", [])) + [list(pl) + [pl[0]] for pl in sd_.get("hatch", [])]})
        fr_img = dict(fr); bb_img = {vn: V[vn]["bb"] for vn in V}
        for s in secs: fr_img[s["key"]] = s["frame"]; bb_img[s["key"]] = s["bb"]
        self._frames_img = fr_img
        sec_views = [s["key"] for s in secs if abs(dot(s["frame"][2], tm)) < 1e-6 and s["key"] in VG]
        self._chain_hidden = []
        if (side_views or sec_views) and len(lv) >= 2:
            base = lv[0] if self.c("level_base") == "back" else lv[-1]
            other = lv[-1] if base == lv[0] else lv[0]
            inner = sorted([L for L in lv if L not in (base, other)], key=lambda L: abs(L - base))
            chain_failed = self._chain_failed
            cand = [other] + inner[: max(0, self.c("max_levels") - 1)]
            chains = {}
            walls2 = [(a_w, b_w) for ax_w, a_w, b_w in self._sheet_walls() if ax_w == 2]
            chained = {KEY(base)}
            for L in cand:
                if any((KEY(L) == KEY(a_w) and KEY(b_w) in chained) or (KEY(L) == KEY(b_w) and KEY(a_w) in chained)
                       for a_w, b_w in walls2):
                    continue
                chained.add(KEY(L))
                placed = False

                def vis_ok(vt, L_):
                    r_, u_ = fr_img[vt][0], fr_img[vt][1]
                    cu, cr = dot(tm, u_), dot(tm, r_)
                    ax_ = 1 if abs(abs(cu) - 1) < 1e-6 else (0 if abs(abs(cr) - 1) < 1e-6 else None)
                    if ax_ is None: return False
                    vl_ = L_ * (cu if ax_ == 1 else cr)
                    ln_ = lambda S: sum(math.hypot(b_[0] - a_[0], b_[1] - a_[1]) for a_, b_ in S)
                    return ln_(VG[vt].on_line(ax_, vl_)) >= ln_(VG[vt].on_line(ax_, vl_, hidden=True))
                vis_v = [v_ for v_ in side_views if vis_ok(v_, L)]
                hid_v = [v_ for v_ in side_views if v_ not in vis_v]
                vis_v += [v_ for v_ in sec_views if vis_ok(v_, L) and VG[v_].on_line(*self._lv_axis(v_, L))]

                def try_views(views, strict):
                    for vt in views:
                        r_, u_ = fr_img[vt][0], fr_img[vt][1]
                        cu, cr = dot(tm, u_), dot(tm, r_)
                        axis = 1 if abs(abs(cu) - 1) < 1e-6 else (0 if abs(abs(cr) - 1) < 1e-6 else None)
                        if axis is None: continue
                        cc = cu if axis == 1 else cr
                        gv = VG[vt]; bbv = bb_img[vt]; o = 1 - axis
                        sides = (("r", True), ("l", False)) if axis == 1 else (("b", False), ("t", True))
                        vl, vb = L * cc, base * cc
                        best_ = None
                        for sd, mx in sides:
                            if not gv.on_line(axis, vl) or not gv.on_line(axis, vb): continue
                            pl = gv.ext_point(axis, vl, mx); pbp = gv.ext_point(axis, vb, mx)
                            edge = (bbv[2] if mx else bbv[0]) if axis == 1 else (bbv[3] if mx else bbv[1])
                            far = list(pl); far[o] = edge + (5 if mx else -5)
                            farb = list(pbp); farb[o] = far[o]
                            n_ = gv.n_crosses(pl, tuple(far), skip_line=(axis, vl)) + gv.n_crosses(pbp, tuple(farb), skip_line=(axis, vb))
                            if strict and n_: continue

                            ln_e = abs(far[o] - pl[o]) + abs(farb[o] - pbp[o])
                            if best_ is None or (n_, ln_e) < (best_[0], best_[3] - 1e-6):
                                best_ = (n_, sd, {"L": L, "pl": pl, "pb": pbp, "edge": edge, "mx": mx, "axis": axis}, ln_e)
                        if best_:
                            chains.setdefault((vt, best_[1]), []).append(best_[2])
                            return True
                    return False

                placed = try_views(vis_v, True)
                vis_in = [v_ for v_ in vis_v if v_ in side_views]
                if not placed and vis_in:
                    q = self._inside_dim(L, base, vis_in, V, VG, plan["chain"])
                    if q:
                        plan["chain"].append(dict(q, base=base, other=other, **{"def": (2, base, L)})); placed = True
                if not placed: placed = try_views(vis_v, False)
                if not placed:
                    placed = try_views(hid_v, True)
                    if not placed and hid_v:
                        q = self._inside_dim(L, base, hid_v, V, VG, plan["chain"])
                        if q:
                            plan["chain"].append(dict(q, base=base, other=other, **{"def": (2, base, L)})); placed = True

                    if placed: self._chain_hidden.append(L)
                if not placed:
                    chain_failed.append((L, base))
            for (vt, sd), lst in chains.items():
                lst.sort(key=lambda q: abs(q["L"] - base))
                for i, q in enumerate(lst):
                    off = 10 + 8 * i + shift.get((vt, sd), 0)
                    plan["chain"].append({"view": vt, "side": sd, "off": off, "base": base, "other": other,
                                          "span": abs(q["L"] - base), "def": (2, base, q["L"]), **q})
                m[vt][sd] = max(m[vt][sd], 10 + 8 * (len(lst) - 1) + 7 + shift.get((vt, sd), 0))

        for gr in groups:
            if gr["view"] and not getattr(self, "_shelves", False): plan["coord"].add(gr["view"])
        for vn in plan["coord"]:
            if vn in m:
                m[vn]["b"] = max(m[vn]["b"], 10); m[vn]["l"] = max(m[vn]["l"], 10)

        self._cut_zones = {}
        for s in secs:
            lvn = s.get("line_view", "main")
            if lvn in m and lvn in V:
                for sd, need in self._cut_line_room(s, lvn, V[lvn]["bb"], kp).items():
                    m[lvn][sd] = max(m[lvn][sd], need)
                for sd, z0, z1, depth in self._cut_line_zones(s, lvn, V[lvn]["bb"], kp):
                    self._cut_zones.setdefault((lvn, sd), []).append((z0, z1, depth))
        if "main" in V:
            for sd, z0, z1, depth in self._full_trace_zones(kp):
                self._cut_zones.setdefault(("main", sd), []).append((z0, z1, depth))
        if self.c("mode") == "full":
            for sd in self._full_trace_sides(): m["main"][sd] = max(m["main"][sd], 40)
        self.margins = m
        self._shift = shift

        for xs in getattr(self, "_x_sheets", []):
            for vn in xs["views"]:
                VG[vn] = _VG(self.d["views"][vn]); m[vn] = {"l": 2, "r": 2, "t": 12, "b": 2}

        self._arrow = None
        if getattr(self, "_x_sheets", []):
            tm_ = fr["main"][2]
            for vt in ("below", "left", "above", "right"):
                if vt not in V or abs(dot(fr[vt][2], tm_)) > 1e-6: continue
                am = _ax_map(fr[vt], fr["main"])
                av = next((i for i in (0, 1) if am[i] and am[i][0] == 2), None)
                if av is None: continue
                C_ = self.d.get("contours") or {}
                zb = C_.get("zmin", None)
                if zb is None: continue
                val = am[av][1] * zb; bbv = V[vt]["bb"]
                side = ("l" if abs(val - bbv[0]) < abs(val - bbv[2]) else "r") if av == 0 else ("b" if abs(val - bbv[1]) < abs(val - bbv[3]) else "t")
                self._arrow = {"view": vt, "av": av, "side": side, "val": val}
                shift[(vt, side)] = shift.get((vt, side), 0) + 24
                m[vt][side] += 24
                break

        fd_on = self.cfg.get("feature_dims", self.c("mode") != "full")
        plan["fdims"] = self._plan_features(V, secs, VG, plan, only_vpt=not fd_on)
        self._traces = self._cut_traces(secs)
        plan["fdims"] += self._plan_chamfers(V, VG, self._traces)
        self._radius_jobs(secs)
        self._assign_offsets(plan)

        self._sec_label_y = {}
        for s in secs:
            if any(q.get("view") == s["key"] and q.get("side") == "t" for q in plan["chain"] + plan["fdims"]):
                self._sec_label_y[s["key"]] = m[s["key"]]["t"] + 2.0
                m[s["key"]]["t"] += 10.0
        uf = _UF()
        for q in plan["chain"] + plan["fdims"]:
            if q.get("def") and q["def"][0] == 2: uf.link(q["def"][1], q["def"][2])

        self._levels_unsized = [(L, base) for L, base in self._chain_failed if not uf.same(L, base)]
        return plan

    CUT_ALONG, CUT_ACROSS, CUT_FRONT = 22.0, 12.5, 1.0
    CUT_DIM_CLEAR = 1.0
    CUT_LINE_GAP = 0.8

    def _cut_line_room(self, s, lvn, bb, kp):
        need = {}
        for X, cs in self._cut_line_ends(s, lvn, bb):
            for sd, reach, dist in (("l", -min(c[0] for c in cs), X[0] - bb[0]), ("r", max(c[0] for c in cs), bb[2] - X[0]),
                                    ("b", -min(c[1] for c in cs), X[1] - bb[1]), ("t", max(c[1] for c in cs), bb[3] - X[1])):
                n_ = reach - max(0.0, dist) * kp
                if n_ > 1e-9:
                    need[sd] = max(need.get(sd, 0.0), n_)
        return {sd: math.ceil(v_ - 1e-9) for sd, v_ in need.items()}

    def _cut_line_zones(self, s, lvn, bb, kp):
        out = []
        tol = 1e-6 * max(1.0, bb[2] - bb[0], bb[3] - bb[1])
        for X, cs in self._cut_line_ends(s, lvn, bb):
            for sd, on, depth, ax in (("l", X[0] - bb[0], -min(c[0] for c in cs), 1), ("r", bb[2] - X[0], max(c[0] for c in cs), 1),
                                      ("b", X[1] - bb[1], -min(c[1] for c in cs), 0), ("t", bb[3] - X[1], max(c[1] for c in cs), 0)):
                if abs(on) <= tol and depth > 1e-9:
                    out.append((sd, X[ax] + min(c[ax] for c in cs) / kp, X[ax] + max(c[ax] for c in cs) / kp, depth))
        return out

    def _full_trace_zones(self, kp):
        if self.c("mode") != "full": return []
        mine = set(x.get("name") for x in (self.c("sections") or []))
        r, u, t = self.d["frames"]["main"]
        fc = dict(self.cfg.get("full") or {})
        hl = float(fc.get("letter_size", 7))
        tw = _ProbeSheet().twidth("Ж (9)", hl)
        depth = 9.5 + 2.0 + tw + 1.0
        across = 8.0 + 1.0 + hl / 2 + 0.25 * hl + 1.0
        out = []
        for nm, sd_ in (self.d.get("sections") or {}).items():
            tr = (sd_.get("trace") or {}).get("main") if isinstance(sd_, dict) else None
            if nm in mine or not tr or not sd_.get("plane"): continue
            (x0_, y0_), (x1_, y1_) = tr
            L = math.hypot(x1_ - x0_, y1_ - y0_)
            if L < 1e-12: continue
            dx, dy = (x1_ - x0_) / L, (y1_ - y0_) / L
            n = sd_["plane"][1]
            vx, vy = -dot(n, r), -dot(n, u); vl = math.hypot(vx, vy) or 1.0
            vx, vy = vx / vl, vy / vl
            for (X, sg) in (((x0_, y0_), -1.0), ((x1_, y1_), 1.0)):
                sx, sy = sg * dx, sg * dy
                cs = [(sx * a - vx * q, sy * a - vy * q) for a in (0.0, depth) for q in (-self.CUT_FRONT, across)]
                if abs(sx) >= abs(sy):
                    out.append(("r" if sx > 0 else "l", X[1] + min(c[1] for c in cs) / kp, X[1] + max(c[1] for c in cs) / kp,
                                max(abs(c[0]) for c in cs)))
                else:
                    out.append(("t" if sy > 0 else "b", X[0] + min(c[0] for c in cs) / kp, X[0] + max(c[0] for c in cs) / kp,
                                max(abs(c[1]) for c in cs)))
        return out

    def _cut_line_ends(self, s, lvn, bb):
        r, u, t = self.d["frames"][lvn]
        p, nrm = s["data"]["plane"]
        if abs(dot(nrm, t)) > 1e-6:
            return []
        d3 = cross(nrm, t)
        d = (dot(d3, r), dot(d3, u)); Ld = math.hypot(*d)
        if Ld < 1e-12:
            return []
        d = (d[0] / Ld, d[1] / Ld)
        P = (dot(p, r), dot(p, u))
        ts = []
        for i, (lo, hi) in enumerate(((bb[0], bb[2]), (bb[1], bb[3]))):
            if abs(d[i]) > 1e-9:
                ts += [(lo - P[i]) / d[i], (hi - P[i]) / d[i]]
        tol = 1e-6 * max(1.0, bb[2] - bb[0], bb[3] - bb[1])
        inside = [tt for tt in ts if all(bb[j] - tol <= P[j] + tt * d[j] <= bb[j + 2] + tol for j in (0, 1))]
        if len(inside) < 2:
            return []
        vt = s["frame"][2]
        vd = (-dot(vt, r), -dot(vt, u)); Lv = math.hypot(*vd) or 1.0
        vd = (vd[0] / Lv, vd[1] / Lv)
        out = []
        for tt, sg in ((min(inside), -1.0), (max(inside), 1.0)):
            X = (P[0] + tt * d[0], P[1] + tt * d[1])
            sx, sy = sg * d[0], sg * d[1]
            out.append((X, [(sx * a - vd[0] * q, sy * a - vd[1] * q) for a in (0.0, self.CUT_ALONG)
                            for q in (-self.CUT_FRONT, self.CUT_ACROSS)]))
        return out

    def _table_values(self, full):
        tab_feats, tab_vals = set(), [set(), set(), set()]
        if full and not full.get("error"):
            for g in full.get("groups", []):
                for f in g["items"]: tab_feats.add("F%d" % f["id"])
            for el in self._elements():
                if el["feature"] in tab_feats:
                    for r_ in el["reqs"]:
                        if r_["axis"] in (0, 1, 2): tab_vals[r_["axis"]].add(KEY(r_["v"]))
        return tab_feats, tab_vals

    def _report_face_scope(self):
        self._elements()
        scope = getattr(self, "_faces_scope", None)
        if scope == "free":
            note = ("free_state: полнота заготовки проверяется по её контуру cfg['flat']; грани экспорта описывают "
                    "форму в изделии и не используются")
        elif scope == "missing":
            note = "в экспорте нет списка граней (faces) — полнота по распознанным элементам"
        else:
            note = None
        if scope == "error":
            self.warn("экспорт граней тела (faces) завершился ошибкой — инвентарь граней не проверен")
        if note and note not in self.report["notes"]:
            self.report["notes"].append(note)

    def _report_unsized_levels(self):
        full = self.report.get("full_model") if self.c("mode") == "full" else None
        zs = set()
        if full and not full.get("error"):
            for g in full.get("groups", []):
                for f in g["items"]:
                    for z_ in (f.get("z0"), f.get("z1")):
                        if isinstance(z_, (int, float)): zs.add(KEY(z_))
            zs |= self._table_values(full)[1][2]
        for L, base in getattr(self, "_levels_unsized", []):
            if KEY(L) in zs:
                self.report["notes"].append("уровень %s от базовой грани (%s) — по таблице «Контуры»" % (
                    num(abs(L - base)), self.c("level_base")))
            else:
                self.warn("уровень %s от базовой грани (%s): ни на одном изображении нет видимого контура этого уровня — "
                          "размер не нанесён, нужен разрез" % (num(abs(L - base)), self.c("level_base")))

    def _inside_dim(self, L, base, side_views, V, VG, taken=()):
        fr = getattr(self, "_frames_img", None) or self.d["frames"]; tm = self.d["frames"]["main"][2]
        for vt in side_views:
            cu, cr = dot(tm, fr[vt][1]), dot(tm, fr[vt][0])
            axis = 1 if abs(abs(cu) - 1) < 1e-6 else (0 if abs(abs(cr) - 1) < 1e-6 else None)
            if axis is None: continue
            cc = cu if axis == 1 else cr
            g = VG[vt]; o = 1 - axis
            vl, vb = L * cc, base * cc
            others = [(tuple(t_["pb"]), tuple(t_["pl"])) for t_ in taken if t_.get("inside") and t_.get("view") == vt]
            sl = g.on_line(axis, vl); sb = g.on_line(axis, vb)
            if not sl or not sb: continue
            for a, b in sorted(sl, key=lambda q: -abs(q[1][o] - q[0][o])):
                om = (a[o] + b[o]) / 2
                pA = [0, 0]; pA[axis] = vb; pA[o] = om
                pB = [0, 0]; pB[axis] = vl; pB[o] = om
                hit = False

                sgn = 1 if axis == 0 else -1
                kmin = self.cfg.get("min_scale") or 1.0
                if abs(vl - vb) * kmin < _ProbeSheet().twidth(num(abs(L - base)), 3.5) + 2: continue
                if _inside_clash(pB, pe_ := pA, axis, others): continue
                for dd in (0.0, 1.5 * sgn, 3.0 * sgn, 5.0 * sgn):
                    qA = list(pA); qB = list(pB); qA[o] += dd; qB[o] += dd
                    for c, d in (g.segs if dd == 0 else g.segs + g.tsegs + g.hsegs):
                        r = _seg_cross(tuple(qA), tuple(qB), c, d)
                        if r and 1e-3 < r[0] < 1 - 1e-3: hit = True; break
                    if hit: break
                if hit: continue
                ends = [q for sg in sb for q in sg]
                cover = any(min(c[o], d[o]) - 1e-6 <= om <= max(c[o], d[o]) + 1e-6 for c, d in sb)
                pe = tuple(pA) if cover else min(ends, key=lambda q: abs(q[o] - om))
                return {"view": vt, "inside": True, "axis": axis, "L": L, "pl": tuple(pB), "pb": pe, "om": om}
        return None

    def _face_axis(self, face):
        bm = self.d["views"]["main"]["bb"]
        C = self.d.get("contours") or {}
        lv = self._levels()
        zlo = lv[0] if lv else C.get("zmin"); zhi = lv[-1] if lv else C.get("zmax")
        return {"left": (0, bm[0]), "right": (0, bm[2]), "bottom": (1, bm[1]), "top": (1, bm[3]),
                "back": (2, zlo), "front": (2, zhi)}.get(face, (None, None))

    def _count_base_dims(self, plan):
        out = {}
        for q in plan["dims"] + plan["chain"] + plan.get("fdims", []):
            d_ = q.get("def")
            if not d_: continue
            for v in (d_[1], d_[2]):
                c_ = out.setdefault((d_[0], KEY(v)), {})
                c_[q["view"]] = c_.get(q["view"], 0) + 1
        bm = self.d["views"]["main"]["bb"]
        if "main" in plan.get("coord", ()):
            for ax, v in ((0, bm[0]), (1, bm[1])):
                c_ = out.setdefault((ax, KEY(v)), {}); c_["main"] = c_.get("main", 0) + 3
        return out

    def _face_pieces(self, face):
        fr = self.d.get("frames") or {}
        if "main" not in fr: return 0
        r, u, t = fr["main"]
        n = {"left": [-x for x in r], "right": r, "bottom": [-x for x in u], "top": u, "back": [-x for x in t], "front": t}.get(face)
        if n is None: return 0
        pl = [f for f in self.d.get("faces") or [] if f.get("surf") == "Plane" and f.get("normal") and f.get("c")
              and dot(f["normal"], n) > 1 - 1e-6]
        if not pl: return 0
        far = max(dot(f["c"], n) for f in pl)
        fs = [f for f in pl if abs(dot(f["c"], n) - far) < 1e-3]

        ext = []
        for f in fs:
            bm, z = f.get("bb_main"), f.get("z")
            if not bm or not z: return len(fs)
            ext.append(((bm[0], bm[2]), (bm[1], bm[3]), tuple(sorted(z))))
        par = list(range(len(ext)))

        def root(i):
            while par[i] != i: par[i] = par[par[i]]; i = par[i]
            return i
        for i in range(len(ext)):
            for j in range(i + 1, len(ext)):
                if all(min(ext[i][a][1], ext[j][a][1]) - max(ext[i][a][0], ext[j][a][0]) >= -0.01 for a in range(3)):
                    par[root(i)] = root(j)
        return len(set(root(i) for i in range(len(ext))))

    def _face_marks(self, bases):
        out = []
        letters = {b.get("face"): b.get("letter") for b in bases if b.get("face") and b.get("letter")}
        pr = _ProbeSheet()
        names = {"flatness": "допуск плоскостности", "straightness": "допуск прямолинейности",
                 "parallelism": "допуск параллельности", "perpendicularity": "допуск перпендикулярности"}
        for g in self.c("geom_tol") or []:
            kind = g.get("kind")
            if kind not in Sheet.GT_SYMBOLS:
                raise ContentRuleError("geom_tol: вид допуска «%s» не поддерживается (%s)" % (kind, ", ".join(Sheet.GT_SYMBOLS)))
            cells = [kind, num(float(g["value"]), 3)]
            if self._face_pieces(g["face"]) > 1:
                cells.append("CZ")
            if g.get("base"):
                L = letters.get(g["base"]) or ("А" if not bases and g["base"] in {b_.get("face") for b_ in self.c("bases") or []}
                                               else None)
                if not L:
                    raise ContentRuleError("geom_tol: база «%s» допуска «%s» не обозначена на чертеже (cfg bases) — рамка "
                                           "ссылалась бы на несуществующую базу (ГОСТ Р 2.308-2023, п. 6.1)" % (g["base"], names[kind]))
                cells.append(L)
            out.append({"kind": "tol", "face": g["face"], "cells": cells, "wh": Sheet.tol_frame_size(pr, cells),
                        "what": names[kind], "view": g.get("view")})
        for rf in self.c("ra_faces") or []:
            txt = rf.get("ra"); meth = rf.get("method") or ("not_processed" if not txt else "none")
            out.append({"kind": "ra", "face": rf["face"], "txt": txt, "method": meth,
                        "wh": Sheet.ra_mark_size(pr, txt, meth), "what": "шероховатость", "view": rf.get("view")})
        for i, f in enumerate(self._auto_sheet_planes()):
            out.append({"kind": "ra", "face": "лист %d" % (i + 1), "plane": f, "txt": None, "method": "not_processed",
                        "wh": Sheet.ra_mark_size(pr, None, "not_processed"), "what": "шероховатость плоскости листа"})
        if self._sheet_marks_apply() and self._ra_form().get("form") == "supply_corner":
            txt, meth = self.c("ra"), self.c("ra_method")
            for i, c_ in enumerate(self._ra_contours):
                pl = sorted([f for f in c_["faces"] if f.get("surf") == "Plane" and f.get("normal") and f.get("bb_main")
                             and f.get("z")], key=lambda f: -(f.get("area") or 0))
                out.append({"kind": "ra", "face": "контур %d" % (i + 1), "planes": pl, "views": [c_["view"]] if c_["view"] else [],
                            "txt": txt, "method": meth, "contour": True, "wh": Sheet.ra_mark_size(pr, txt, meth, contour=True),
                            "what": "шероховатость кромок"})
            if not getattr(self, "_shelves", False):
                for g in self.hole_groups():
                    if not g["view"] or not g["pts"]: continue
                    h, rec = g["pts"][0][2], g["pts"][0][3]
                    out.append({"kind": "ra", "face": self._ra_hole_face(g), "group": g["index"],
                                "hole": (g["view"], tuple(self.project_pt(h["foot"], g["view"])), rec["dmax"] / 2),
                                "txt": txt, "method": meth, "wh": Sheet.ra_mark_size(pr, txt, meth), "what": "шероховатость"})
        return out

    @staticmethod
    def _ra_hole_face(g):
        return "отверстия %s (%s)" % (g["label"], g["txt"])

    def _sheet_marks_apply(self):
        return (bool(getattr(self, "_sheet_s", None)) and bool(self.cfg.get("sheet_planes", True))
                and not self.cfg.get("ra_faces") and not self.free and self.c("ra_method") != "not_processed")

    def _ra_form(self):
        want = self.c("ra_form") or "auto"
        if want not in RA_FORMS:
            raise ContentRuleError("ra_form «%s»: допустимо %s" % (want, ", ".join(RA_FORMS)))
        planes = self._sheet_planes() if self._sheet_marks_apply() else []
        if not planes:
            if want == "supply_corner" and self.c("ra_method") != "not_processed":
                raise ContentRuleError(
                    "ra_form «supply_corner»: знак √○ в углу — состояние поставки материала определённого профиля и "
                    "размера (ГОСТ 2.309-73 пп. 1.4, 2.7, черт. 14); у детали нет плоскостей листа по графе 3 «Лист s …» "
                    "(или заданы ra_faces / sheet_planes = false / заготовка в свободном состоянии)")
            self._ra_contours = []
            return {"form": None}
        contours = sheet_edge_contours(self.d.get("faces") or [], planes, self._sheet_s, self.d["frames"],
                                       [v for v in _EDGE_ON_VIEWS if v in self.view_names()])
        groups = self.hole_groups()
        n1, n2 = len(planes), len(contours) + len(groups)
        closed = bool(contours) and all(c_["view"] for c_ in contours) and all(g["view"] for g in groups)
        form = want if want != "auto" else ("supply_corner" if closed and n2 <= n1 else "removal_corner")
        self._ra_contours = contours
        rep = {"form": form, "choice": "cfg" if want != "auto" else "auto", "signs_removal_corner": n1,
               "signs_supply_corner": n2, "contours": [{"view": c_["view"], "faces": [f.get("name") for f in c_["faces"]]}
                                                       for c_ in contours],
               "hole_groups": len(groups), "closed": closed}
        self.report["ra_form"] = rep
        return rep

    def _sheet_planes(self):
        s_ = getattr(self, "_sheet_s", None)
        if not s_: return []
        fs = [f for f in self.d.get("faces") or [] if f.get("surf") == "Plane" and f.get("normal") and f.get("c")
              and f.get("bb_main") and f.get("z")]
        fr = self.d["frames"]["main"]
        box = lambda f: [(f["bb_main"][0], f["bb_main"][2]), (f["bb_main"][1], f["bb_main"][3]), tuple(sorted(f["z"]))]
        out = []
        for f in fs:
            for g in fs:
                if g is f or dot(f["normal"], g["normal"]) > -1 + 1e-6: continue
                dd = dot([g["c"][i] - f["c"][i] for i in range(3)], f["normal"])
                if abs(dd + s_) > 1e-3: continue
                bf, bg = box(f), box(g)
                nm = [abs(dot(f["normal"], fr[j])) for j in range(3)]
                if all(min(bf[j][1], bg[j][1]) - max(bf[j][0], bg[j][0]) > 0.01 for j in range(3) if nm[j] < 1 - 1e-6):
                    out.append(f); break
        return out

    def _auto_sheet_planes(self):
        if not self._sheet_marks_apply(): return []
        if self._ra_form().get("form") == "supply_corner": return []
        return self._sheet_planes()

    def _plane_place(self, f, V, VG, views=None):
        fr = self.d["frames"]; main = fr["main"]
        n = f["normal"]
        bx = (f["bb_main"][0], f["bb_main"][1], min(f["z"]), f["bb_main"][2], f["bb_main"][3], max(f["z"]))
        for vn in (views if views is not None else _EDGE_ON_VIEWS):
            if vn not in V: continue
            rv, uv, tv = fr[vn]
            if abs(dot(n, tv)) > 1e-6: continue
            if abs(abs(dot(n, rv)) - 1) < 1e-6: axis, cn = 0, dot(n, rv)
            elif abs(abs(dot(n, uv)) - 1) < 1e-6: axis, cn = 1, dot(n, uv)
            else: continue
            val = dot(f["c"], (rv, uv)[axis]); o = 1 - axis
            R = box_in_view(bx, main, rv, uv)
            lo, hi = R[o], R[o + 2]
            segs = []
            for a_, b_ in VG[vn].on_line(axis, val):
                s0, s1 = sorted((a_[o], b_[o]))
                c0, c1 = max(s0, lo), min(s1, hi)
                if c1 - c0 < 1.0: continue
                q0 = [0.0, 0.0]; q0[axis] = val; q0[o] = c0
                q1 = [0.0, 0.0]; q1[axis] = val; q1[o] = c1
                segs.append((tuple(q0), tuple(q1)))
            if not segs: continue
            a_, b_ = max(segs, key=lambda sg: abs(sg[1][o] - sg[0][o]))
            p = [0.0, 0.0]; p[axis] = val; p[o] = (a_[o] + b_[o]) / 2
            mx = cn > 0
            side = ("r" if mx else "l") if axis == 0 else ("t" if mx else "b")
            ang = (0 if mx else 180) if axis == 0 else (90 if mx else 270)
            return {"view": vn, "p": tuple(p), "ang": ang, "side": side, "letter": None, "face": None, "axis": axis,
                    "segs": segs, "main_axis": None, "main_val": None, "forced": False}
        return None

    def _base_place(self, b, V, VG):
        fr = self.d["frames"]
        if "p" in b:
            vn = b["view"]; dx, dy = b.get("dir", (0, -1))
            side = "l" if dx < -0.5 else "r" if dx > 0.5 else ("b" if dy < 0 else "t")
            return {"view": vn, "p": tuple(b["p"]), "ang": math.degrees(math.atan2(dy, dx)), "side": side, "letter": b["letter"]}
        r, u, t = fr["main"]
        face = b.get("face", "back")
        nmap = {"left": [-x for x in r], "right": r, "bottom": [-x for x in u], "top": u, "back": [-x for x in t], "front": t}
        n = nmap[face]
        order = [b["view"]] if b.get("view") else []
        default = [v for v in ("main", "below", "left", "above", "right") if v not in order]

        ax_, val_ = self._face_axis(face)
        cnt = (getattr(self, "_base_dims", {}) or {}).get((ax_, KEY(val_)), {}) if val_ is not None else {}
        order += sorted(default, key=lambda v: (-cnt.get(v, 0), default.index(v)))
        for vn in order:
            if vn not in V: continue
            rv, uv, tv = fr[vn]
            if abs(dot(n, tv)) > 1e-6: continue
            bb = V[vn]["bb"]
            if abs(abs(dot(n, rv)) - 1) < 1e-6:
                axis = 0; mx = dot(n, rv) > 0; val = bb[2] if mx else bb[0]; side = "r" if mx else "l"
                ang = 0 if mx else 180
            else:
                axis = 1; mx = dot(n, uv) > 0; val = bb[3] if mx else bb[1]; side = "t" if mx else "b"
                ang = 90 if mx else 270
            segs = VG[vn].on_line(axis, val)
            if not segs:
                c, segs = VG[vn].edge_near(axis, val, -1 if mx else 1)
                if segs: self.warn("база %s (%s): грань на виде «%s» в %s мм от габарита — символ на грани"
                                   % (b.get("letter"), face, VIEW_NAME.get(vn, vn), num(abs(c - val), 3)))
            if not segs: continue

            o = 1 - axis
            avoid = []
            for s in getattr(self, "_secs", []):
                if s.get("line_view", "main") != vn: continue
                pp, nn = s["data"]["plane"]
                d3 = cross(nn, tv)
                avoid.append(((dot(pp, rv), dot(pp, uv)), (dot(d3, rv), dot(d3, uv))))
            if vn == "main" and self.c("mode") == "full":
                mine = set(x.get("name") for x in (self.c("sections") or []))
                for nm, sd_ in (self.d.get("sections") or {}).items():
                    tr = (sd_.get("trace") or {}).get("main") if isinstance(sd_, dict) else None
                    if nm in mine or not tr: continue
                    (x0_, y0_), (x1_, y1_) = tr
                    avoid.append(((x0_, y0_), (x1_ - x0_, y1_ - y0_)))
            kmin = self.cfg.get("min_scale") or 1.0
            p = p0 = None
            dfar = -1.0
            for f in ([b["at"]] if "at" in b else []) + [0.5, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9, 0.05, 0.95]:
                target = bb[o] + (bb[o + 2] - bb[o]) * f
                best = None
                for a_, b_ in segs:
                    lo, hi = sorted((a_[o], b_[o]))
                    q = min(max(target, lo), hi)
                    if best is None or abs(q - target) < abs(best - target): best = q
                cand = [0, 0]; cand[axis] = segs[0][0][axis]; cand[o] = best

                dmin = min([abs((cand[0] - px) * dy - (cand[1] - py) * dx) / (math.hypot(dx, dy) or 1)
                            for (px, py), (dx, dy) in avoid] + [1e9])
                if dmin >= 15.0 / kmin: p = tuple(cand); break
                if dmin > dfar: dfar, p0 = dmin, tuple(cand)
            if p is None:
                p = p0
            return {"view": vn, "p": p, "ang": ang, "side": side, "letter": b["letter"], "face": face,
                    "axis": axis, "segs": segs, "main_axis": ax_, "main_val": val_, "forced": bool(b.get("view"))}
        self.warn("база %s (%s): грань не видна ребром ни на одном виде — не нанесена" % (b.get("letter"), face))
        return None

    def _layout(self, k, V, secs, extra=()):
        m = self.margins
        G = self.c("gap")
        fr = self.d["frames"]
        bm = V["main"]["bb"]
        wm, hm = (bm[2] - bm[0]) * k, (bm[3] - bm[1]) * k
        org = {"main": (-bm[0] * k, -bm[1] * k)}
        box = {"main": (0, 0, wm, hm)}
        ents = [(vn, V[vn]["bb"], fr[vn], vn) for vn in V if vn != "main"]
        for s in secs: ents.append((s["key"], s["bb"], s["frame"], s["slot"]))
        for e in extra: ents.append((e["key"], e["bb"], None, e["slot"]))
        ru = fr["main"]
        same_u = lambda f: f is not None and abs(dot(f[1], ru[1]) - 1) < 1e-6
        same_r = lambda f: f is not None and abs(dot(f[0], ru[0]) - 1) < 1e-6
        rowR = [e for e in ents if e[3] == "left"] + [e for e in ents if e[3] == "extra"]
        x = wm; prev = "main"
        for name, bb, f, slot in rowR:
            x += max(G, m[prev]["r"] + m[name]["l"] + 6)
            oy = org["main"][1] if same_u(f) else hm / 2 - (bb[1] + bb[3]) / 2 * k
            org[name] = (x - bb[0] * k, oy)
            box[name] = (x, oy + bb[1] * k, x + (bb[2] - bb[0]) * k, oy + bb[3] * k)
            x = box[name][2]; prev = name
        for name, bb, f, slot in [e for e in ents if e[3] == "right"]:
            xr = -max(G, m["main"]["l"] + m[name]["r"] + 6)
            oy = org["main"][1] if same_u(f) else hm / 2 - (bb[1] + bb[3]) / 2 * k
            org[name] = (xr - bb[2] * k, oy)
            box[name] = (xr - (bb[2] - bb[0]) * k, oy + bb[1] * k, xr, oy + bb[3] * k)
        y = 0; prev = "main"
        for name, bb, f, slot in [e for e in ents if e[3] == "below"]:
            y -= max(G, m[prev]["b"] + m[name]["t"] + 6)
            ox = org["main"][0] if same_r(f) else wm / 2 - (bb[0] + bb[2]) / 2 * k
            org[name] = (ox, y - bb[3] * k)
            box[name] = (ox + bb[0] * k, y - (bb[3] - bb[1]) * k, ox + bb[2] * k, y)
            y = box[name][1]; prev = name
        y = hm; prev = "main"
        for name, bb, f, slot in [e for e in ents if e[3] == "above"]:
            y += max(G, m[prev]["t"] + m[name]["b"] + 6)
            ox = org["main"][0] if same_r(f) else wm / 2 - (bb[0] + bb[2]) / 2 * k
            org[name] = (ox, y - bb[1] * k)
            box[name] = (ox + bb[0] * k, y, ox + bb[2] * k, y + (bb[3] - bb[1]) * k)
            y = box[name][3]; prev = name

        for name, bb, f, slot in [e for e in ents if e[3] == "corner"]:
            xl = max([b_[2] + m[n_]["r"] for n_, b_ in box.items()] + [wm + m["main"]["r"]]) if not rowR else                 min(box[n_][0] - m[n_]["l"] for n_, b_, f_, s_ in rowR)
            xl += m[name]["l"]
            ytop = min(-m["main"]["b"], min([b_[1] - m[n_]["b"] for n_, b_ in box.items() if n_ in [e_[0] for e_ in rowR]] + [0]))
            ytop -= max(G, m[name]["t"] + 6)
            org[name] = (xl - bb[0] * k, ytop - bb[3] * k)
            box[name] = (xl, ytop - (bb[3] - bb[1]) * k, xl + (bb[2] - bb[0]) * k, ytop)
        ext = [1e9, 1e9, -1e9, -1e9]
        for name, b in box.items():
            mm_ = m[name]
            ext = [min(ext[0], b[0] - mm_["l"]), min(ext[1], b[1] - mm_["b"]), max(ext[2], b[2] + mm_["r"]), max(ext[3], b[3] + mm_["t"])]
        return org, box, ext

    def _sections(self):
        out = []
        data_secs = self.d.get("sections") or {}
        fr = self.d["frames"]
        for s in self.c("sections") or []:
            name = s["name"]
            sd = data_secs.get(name)
            if not sd:
                self.warn("разрез «%s»: в экспорте нет parts[id]['sections']['%s'] = {'plane': [p, n], 'vh': [...], "
                          "'hatch': [[...]]} — разрез не построен" % (name, name))
                continue
            n = sd["plane"][1]
            frame = sd.get("frame")
            vn_f = None
            if not frame:
                for vn, f in fr.items():
                    if dot(f[2], n) > 1 - 1e-6: frame = f; vn_f = vn; break
            if not frame:
                self.warn("разрез «%s»: плоскость не параллельна основной плоскости проекций и нет 'frame'" % name)
                continue
            pts = [q for pl in sd.get("vh", []) + sd.get("hatch", []) for q in pl]
            if not pts: self.warn("разрез «%s»: пустая геометрия" % name); continue
            bb = sd.get("bb") or [min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)]
            slot = s.get("slot")
            if not slot:
                slot = vn_f if vn_f in ("below", "left", "above", "right") and vn_f not in self.view_names() else "extra"
            out.append({"key": "sec:" + name, "name": name, "data": sd, "frame": frame, "bb": bb, "slot": slot,
                        "line_view": s.get("line_view", "main"), "letter": s.get("letter")})
        return out

    def _bases3(self):
        bm = self.d["views"]["main"]["bb"]
        faces = [b.get("face") for b in (self.c("bases") or []) if isinstance(b, dict)]
        bx = bm[2] if ("right" in faces and "left" not in faces) else bm[0]
        by = bm[3] if ("top" in faces and "bottom" not in faces) else bm[1]
        lv = self._levels()
        bz = (lv[0] if self.c("level_base") == "back" else lv[-1]) if lv else None
        return [bx, by, bz]

    def _fsrc(self):
        if "_fsrc_" in self.__dict__: return self._fsrc_
        res = {"source": "contours", "why": "", "model": None, "params": [], "corners": {}, "apex": [], "centres": [],
               "chamfers": {}, "replaced": []}
        if self.c("mode") == "full":
            res["why"] = "вариант full: источник требований — контуры экспорта (модель элементов для него — инкремент N2.9)"
        elif self._export.get("brep") is None:
            res["why"] = "нет модели элементов: экспорт без B-rep детали"
        elif (self._export.get("brep") or {}).get("error"):
            res["why"] = "нет модели элементов: экспорт B-rep с ошибкой"
        else:
            from . import eskd_features as _ef
            try:
                m = _ef.analyse_cached(self._export, technology=self.c("technology"))
            except Exception as e:
                m = {"error": "%s: %s" % (type(e).__name__, e)}
            ok, why = _ef.drawing_source(m, free=bool(getattr(self, "free", None)) or bool(self.c("free_state")))
            res["why"] = why
            if ok:
                res["source"] = "model"; res["model"] = m
                res["params"] = _ef.parameters(m, self._export)
                res["corners"] = {(KEY(x), KEY(y), KEY(r)): v for (x, y, r), v in _ef.corner_walls(m, self._export).items()}

                if not self.c("_debug_tangent_centres"):
                    res["tangent"] = {(KEY(x), KEY(y)): v for (x, y), v in _ef.tangent_centres(self._export).items()}
                cen = {}
                for p_ in res["params"]:
                    if p_["axis"] in (0, 1, 2) and p_["param"].startswith("центр R"):
                        cen.setdefault((p_["key"], p_["face"]), {})[p_["axis"]] = p_["v"]
                    elif p_["axis"] == "apex":
                        res["apex"].append(p_)
                    elif p_["axis"] == "chamfer" and p_["v"].get("feature"):
                        res["chamfers"].setdefault(p_["v"]["feature"], []).append(p_)
                res["centres"] = list(cen.values())
        self._fsrc_ = res
        self.report["feature_source"] = {"source": res["source"], "why": res["why"], "replaced": res["replaced"]}
        return res

    def _corner_reqs(self, el, corners):
        out, add = [], []
        tang = self._fsrc().get("tangent") or {}
        for r_ in el["reqs"]:
            cen_ = r_["axis"] in (0, 1) and r_["what"].startswith("центр дуги")
            w = corners.get(r_.get("circle")) if cen_ else None
            w = (w or {}).get(r_["axis"])
            tg_ = tang.get(tuple(r_["circle"][:2])) if cen_ and r_.get("circle") else None
            if w is None and tg_:
                self._fsrc_["replaced"].append("%s: %s %s=%s → не размер: дугу задают касательные и R — %s (ГОСТ 2.307 "
                                               "пп. 4.2, 5.34, 5.35)" % (el["feature"], r_["what"], AXIS_NAME[r_["axis"]],
                                                                        num(r_["v"]), "; ".join(tg_)))
                continue
            if w is None:
                out.append(r_); continue
            self._fsrc_["replaced"].append("%s: %s %s=%s → стенка %s %s=%s (ГОСТ 2.307 п. 4.2)" % (
                el["feature"], r_["what"], AXIS_NAME[r_["axis"]], num(r_["v"]), w[1], AXIS_NAME[r_["axis"]], num(w[0])))
            add.append((r_["axis"], w))
        for ax, (v, nm) in add:
            if not any(q["axis"] == ax and KEY(q["v"]) == KEY(v) for q in out):
                out.append({"axis": ax, "v": v, "pts": [], "alt": [], "what": "стенка %s" % nm})
        return out

    def _apex_reqs(self, el):
        aps = self._fsrc()["apex"]
        if not aps: return el
        fr = self.d["frames"]; main = fr["main"]
        out = []; a_ = None
        for r_ in el["reqs"]:
            a_ = r_.get("arc") or a_
            hit = None
            if r_.get("vpt") is not None and r_["axis"] in (0, 1, 2) and a_ is not None:
                for p_ in aps:
                    ap = p_["v"]
                    if ap["axis"] != r_["axis"] or ap["centre_off"] <= 1e-4 or abs(ap["c"] - r_["v"]) > 1e-3 \
                            or abs(ap["R"] - a_["R"]) > 1e-3:
                        continue
                    hit = p_; break
            if hit is None:
                out.append(r_); continue
            ap = hit["v"]; vn = a_["view"]
            amap = _ax_map(fr[vn], main)
            av = next(i for i in (0, 1) if amap[i][0] == ap["axis"])
            q = list(a_["c"]); q[av] = amap[av][1] * ap["v"]
            out.append({"axis": ap["axis"], "v": ap["v"], "pts": [], "alt": [], "apex": {vn: tuple(q)}, "anchor": ap["w"],
                        "what": "вершина дуги R%s (глубина %s от %s)" % (num(ap["R"]), num(ap["depth"]), ap["from"]),
                        "feat": hit["key"], "param": hit["param"]})
            self._fsrc_["replaced"].append("%s: центр дуги R%s %s=%s (за гранью %s на %s) → глубина %s до вершины дуги от %s "
                                           "(ГОСТ 2.307 п. 5.16)" % (el["feature"], num(ap["R"]), AXIS_NAME[ap["axis"]],
                                                                    num(r_["v"]), ap["from"], num(ap["centre_off"]),
                                                                    num(ap["depth"]), ap["from"]))
        el["reqs"] = out
        return el

    def _edge_sign_of(self, e):
        fs = self._fsrc()
        if fs["source"] != "model" or not e.get("feature"): return None
        names = set(f.get("final") for f in e.get("faces", []) if f.get("final"))
        names |= set(n for f in e.get("faces", []) for n in (f.get("finals") or []))
        for p_ in fs["chamfers"].get(e["feature"], []):
            v = p_["v"]
            if not v.get("profile") or "arc" not in (v.get("on") or []) or not set(v.get("faces") or []) & names: continue
            lg = v.get("legs") or []
            if len(lg) == 2 and abs(lg[0] - lg[1]) < 1e-4: return v
        return None

    def _bind_params(self, elems):
        fs = self._fsrc()
        if fs["source"] != "model": return
        idx = {}
        for p_ in fs["params"]:
            if p_["axis"] in (0, 1, 2): idx.setdefault((p_["axis"], KEY(p_["v"])), p_)
            elif p_["axis"] == "apex": idx.setdefault((p_["v"]["axis"], KEY(p_["v"]["v"])), p_)
        n = bound = 0; unb = []
        for el in elems:
            for r_ in el["reqs"]:
                if r_["axis"] not in (0, 1, 2) or not isinstance(r_["v"], (int, float)): continue
                n += 1
                if r_.get("feat"): bound += 1; continue
                hit = next((idx[(r_["axis"], KEY(v_))] for v_ in [r_["v"]] + [w for w, q in r_["alt"]]
                            if (r_["axis"], KEY(v_)) in idx), None)
                if hit is None:
                    if len(unb) < 20: unb.append("%s %s=%s (%s)" % (el["feature"], AXIS_NAME[r_["axis"]], num(r_["v"]), r_["what"]))
                    continue
                r_["feat"], r_["param"] = hit["key"], hit["param"]; bound += 1
        self.report["feature_source"]["bound"] = {"requirements": n, "bound": bound, "unbound": unb}

    def _model_centre(self, vn, pt):
        fs = self._fsrc()
        if fs["source"] != "model" or not pt: return False
        if (vn, KEY(pt[0]), KEY(pt[1])) not in getattr(self, "_marks_done", set()): return False
        frm = (getattr(self, "_frames_img", {}) or {}).get(vn) or self.d["frames"].get(vn)
        if not frm: return False
        am = _ax_map(frm, self.d["frames"]["main"])
        if None in am: return False
        pm = {am[i][0]: am[i][1] * pt[i] for i in (0, 1)}
        return any(all(j in c and abs(c[j] - pm[j]) < 1e-3 for j in pm) for c in fs["centres"])

    def _elements(self):
        if "_elems" in self.__dict__: return self._elems
        out = []
        C = self.d.get("contours") or {}
        fr = self.d["frames"]["main"]
        zreal = set(KEY(v) for v in self._levels())
        eb = self.d.get("edges_blends") or []
        eb = eb if isinstance(eb, list) else []

        hc = set()
        for h in self.d.get("holes", []):
            if abs(abs(dot(h["a"], fr[2])) - 1) > 1e-6: continue
            c2 = (dot(h["foot"], fr[0]), dot(h["foot"], fr[1]))
            for r in set([s_.get("d", 0) / 2 for s_ in h["segs"]] + [dd / 2 for s_ in h["segs"] for tt, dd in s_.get("ends", [])]):
                if r > 0: hc.add((KEY(c2[0]), KEY(c2[1]), KEY(r)))
        hole_arc = lambda r_: (r_["axis"] == "r" and tuple(KEY(x) for x in r_["v"]) in hc) or (r_.get("circle") in hc)
        corners = self._fsrc()["corners"]
        if C and "error" not in C:
            implied = set()
            for f in C.get("features", []):
                el = {"feature": "F%d" % f["id"], "kind": f["kind"], "open": f.get("open"),
                      "z": [f["z0"], f["z1"]], "bb": f.get("bb"), "reqs": feature_requirements(f), "segs": f["segs"]}
                el["reqs"] = [r_ for r_ in el["reqs"] if (r_["axis"] != 2 or KEY(r_["v"]) in zreal) and not hole_arc(r_)]
                if corners:
                    el["reqs"] = self._corner_reqs(el, corners)
                for r_ in el["reqs"]:
                    sg_ = r_.get("seg") if r_["axis"] == "emd" else None
                    if sg_ and sg_.get("pts"):
                        xs_ = [q[0] for q in sg_["pts"]]; ys_ = [q[1] for q in sg_["pts"]]
                        ch = self._on_chamfer({"bb_main": [min(xs_), min(ys_), max(xs_), max(ys_)], "z": [f["z0"], f["z1"]]}, eb)
                        if ch is not None:
                            r_.update({"axis": "chamfer", "v": ch, "what": "участок контура на фаске B%d" % (ch + 1)})

                for s_ in f["segs"]:
                    if s_["type"] != "line" or s_.get("approx") or _const_axis(s_) is not None: continue
                    (x0_, y0_), (x1_, y1_) = s_["p"]
                    ch = self._on_chamfer({"bb_main": [min(x0_, x1_), min(y0_, y1_), max(x0_, x1_), max(y0_, y1_)],
                                           "z": [f["z0"], f["z1"]]}, eb)
                    if ch is None: continue
                    ends = [(x0_, y0_), (x1_, y1_)]
                    left = []
                    for r_ in el["reqs"]:
                        if r_["axis"] in (0, 1) and r_["what"] == "конец наклонной кромки" and \
                                any(KEY(q[r_["axis"]]) == KEY(r_["v"]) and r_["pts"] and KEY(r_["pts"][0][0]) == KEY(q[0])
                                    and KEY(r_["pts"][0][1]) == KEY(q[1]) for q in ends):
                            continue
                        left.append(r_)
                    if len(left) < len(el["reqs"]):
                        left.append({"axis": "chamfer", "v": ch, "pts": [], "alt": [], "what": "кромка фаски B%d" % (ch + 1)})
                    el["reqs"] = left
                for r_ in el["reqs"]:
                    ck = tuple(KEY(x) for x in r_["v"]) if r_["axis"] == "r" else None
                    if ck and not any(q.get("circle") == ck for q in el["reqs"]):
                        implied.add(ck)
                out.append(el)
            for el in out:
                el["reqs"] = [r_ for r_ in el["reqs"] if not (r_.get("circle") and r_["circle"] in implied)]
            self._identical(C, out)
            arcs = self._profile_arcs()
            for i, u in enumerate(C.get("unsupported") or []):
                el = {"feature": "U%d" % (i + 1), "kind": "spline" if u.get("kind") != "non_prismatic" else "wall",
                      "what": "%s %s" % (u.get("kind"), u.get("type")), "bb": u.get("bb_main"), "z": u.get("z")}
                ch = self._on_chamfer(u, eb)
                fb_ = self._fillet_of_face(u, eb)
                if u.get("explained_by_arc"):
                    el["reqs"] = [{"axis": "in_table", "v": None, "pts": [], "alt": [], "what": "сплайн = дуга / отрезок таблицы"}]
                elif fb_ is not None:
                    el["kind"] = "fillet_face"
                    el["reqs"] = [{"axis": "fillet", "v": float(eb[fb_].get("r") or 0), "pts": [], "alt": [], "blend": fb_,
                                   "what": "грань скругления R%s (B%d)" % (num(eb[fb_].get("r") or 0), fb_ + 1)}]
                elif ch is not None:
                    el["kind"] = "chamfer_face"
                    el["reqs"] = [{"axis": "chamfer", "v": ch, "pts": [], "alt": [], "what": "грань фаски B%d" % (ch + 1)}]
                elif u.get("kind") != "non_prismatic":
                    el["reqs"] = [{"axis": "emd", "v": None, "pts": [], "alt": [], "what": "сплайн"}]
                elif self._in_blend(u, eb):
                    el["reqs"] = [{"axis": "emd", "v": None, "pts": [], "alt": [], "what": "скругление / гиб (edges_blends)",
                                   "bend_r": self._in_blend(u, eb, radius=True)}]
                else:
                    reqs = []
                    for a_ in arcs:
                        if not self._arc_overlaps(a_, u): continue
                        reqs.append({"axis": "r", "v": (a_["c"][0], a_["c"][1], a_["R"]), "pts": [], "alt": [], "arc": a_,
                                     "what": "R%s (%s)" % (num(a_["R"]), VIEW_NAME.get(a_["view"], a_["view"]))})
                        for ax, v in a_["cm"].items():
                            if not any(q["axis"] == ax and KEY(q["v"]) == KEY(v) for q in reqs):
                                lo, hi = a_["rng"][ax]
                                alt = [(w, None) for w in (v - a_["R"], v + a_["R"]) if lo - 0.01 <= w <= hi + 0.01]
                                reqs.append({"axis": ax, "v": v, "pts": [], "alt": alt, "vpt": {a_["view"]: a_["c"]},
                                             "what": "центр дуги R%s" % num(a_["R"])})
                    el["reqs"] = reqs or [{"axis": "wall", "v": None, "pts": [], "alt": [],
                                           "what": "стенка не параллельна направлению взгляда, профиль не найден"}]
                    self._apex_reqs(el)
                out.append(el)

        if C and "error" not in C and not self.c("_debug_no_arc_elems"):
            used = set(id(r_["arc"]) for el in out for r_ in el["reqs"] if r_.get("arc"))
            for j, a_ in enumerate(self._profile_arcs()):
                if id(a_) in used or self._arc_on_blend(a_, eb): continue
                out.append(self._apex_reqs(self._arc_element("V%d" % (j + 1), a_, "wall",
                                                             "дуга на виде «%s»" % VIEW_NAME.get(a_["view"], a_["view"]))))
        holes = self.d.get("holes", [])
        for i, L in enumerate(self.d.get("levels", [])):
            if L["area"] <= 4 or _hole_face(L, holes): continue
            ax = next((j for j in range(3) if abs(abs(dot(L["n"], fr[j])) - 1) < 1e-6), None)
            if ax is None: continue
            v = dot(L["c"], fr[ax])
            out.append({"feature": "L%d" % (i + 1), "kind": "level", "what": "плоская грань ⟂ %s" % AXIS_NAME[ax],
                        "reqs": [{"axis": ax, "v": v, "pts": [], "alt": [], "what": "положение грани"}]})
        for i, e in enumerate(eb):
            fs_ = e.get("faces", [])
            if fs_ and not any(f.get("final") or f.get("finals") for f in fs_):
                continue
            if e.get("kind") == "fillet":
                out.append({"feature": "B%d" % (i + 1), "kind": "fillet", "what": "%s R%s" % (e.get("label") or e.get("feature"), num(e.get("r") or 0)),
                            "reqs": [{"axis": "fillet", "v": float(e.get("r") or 0), "pts": [], "alt": [], "blend": i,
                                      "what": "скругление ребра R%s" % num(e.get("r") or 0)}]})
            else:
                faces = e.get("faces", [])
                spl = bool(faces) and all((f.get("surf") or "") in SPLINE_SURF for f in faces)
                out.append({"feature": "B%d" % (i + 1), "kind": e.get("kind") or "blend",
                            "what": "%s %s" % (e.get("label") or e.get("feature"), num(e.get("size") or 0)),
                            "reqs": [{"axis": "emd" if spl else "chamfer", "v": i, "pts": [], "alt": [],
                                      "what": "фаска сплайновой поверхностью" if spl else "фаска %s×45°" % num(e.get("size") or 0)}]})
        out += self._face_inventory(out, eb)
        self._elems = out
        self._bind_params(out)
        return out

    def _face_inventory(self, elems, eb):
        faces = self.d.get("faces")

        if self.free:
            self.report["faces_inventory"] = {"faces": None, "by": {}, "uncovered": []}
            self._faces_scope = "free"
            return []
        if not isinstance(faces, list) or not faces:
            self.report["faces_inventory"] = {"faces": None, "by": {}, "uncovered": []}
            self._faces_scope = "error" if isinstance(faces, dict) and faces.get("error") else "missing"
            return []
        self._faces_scope = "faces"
        fr = self.d["frames"]["main"]; r, u, t = fr
        blend_names = set()
        bfaces = []
        for e in eb:
            for f in e.get("faces", []):
                if f.get("final"): blend_names.add(f["final"])
                blend_names.update(f.get("finals") or [])
                if f.get("bb_main") and f.get("z"): bfaces.append(f)

        def in_blend_face(f):
            b_, z_ = f.get("bb_main"), f.get("z")
            if not b_ or not z_: return False
            for g_ in bfaces:
                if (g_.get("surf") or "") != f.get("surf"): continue
                if g_.get("r") and f.get("r") and abs(float(g_["r"]) - float(f["r"])) > 0.01: continue
                gb, gz = g_["bb_main"], g_["z"]
                if gb[0] - 0.05 <= b_[0] and b_[2] <= gb[2] + 0.05 and gb[1] - 0.05 <= b_[1] and b_[3] <= gb[3] + 0.05                         and gz[0] - 0.05 <= z_[0] and z_[1] <= gz[1] + 0.05:
                    return True
            return False
        arcs_feat = []
        incl = []
        for f in (self.d.get("contours") or {}).get("features", []):
            for sg in f["segs"]:
                if sg["type"] in ("arc", "circle"): arcs_feat.append((sg["c"][0], sg["c"][1], sg["r"]))
                if sg["type"] == "line" and _const_axis(sg) is None: incl.append(sg["p"])
        pos = {0: [], 1: [], 2: []}
        for el in elems:
            for r_ in el["reqs"]:
                if r_["axis"] in (0, 1, 2) and r_.get("v") is not None:
                    pos[r_["axis"]].append(r_["v"])
                    pos[r_["axis"]] += [w for w, _ in r_.get("alt", [])]
        parcs = [r_["arc"] for el in elems for r_ in el["reqs"] if r_.get("arc")]
        holes = self.d.get("holes", [])
        holes_x = self.d.get("_holes_export", holes)
        out, by, unc = [], {}, []
        for i, f in enumerate(faces):
            nm = f.get("name") or "Face%d" % (i + 1)
            su = f.get("surf", "")
            cov = None
            hi = f.get("hole")
            if f.get("blend") or nm in blend_names or in_blend_face(f):
                cov = "blend"
            elif isinstance(hi, int) and 0 <= hi < len(holes_x):
                if any(s_.get("kind") == "cyl" for s_ in holes_x[hi].get("segs", [])): cov = "hole"
            elif su in SPLINE_SURF:
                cov = "emd"
            elif su in ("Cylinder", "Cone") and f.get("axis") and (f.get("center") or f.get("apex")):
                a = f["axis"]; c = f.get("center") or f.get("apex")
                ring = f.get("inner") is not False and (su == "Cone" or float(f.get("u_span", 360.0)) >= 270.0)
                if ring and "hole" not in f:
                    for h in holes:
                        if abs(abs(dot(a, h["a"])) - 1) > 1e-6: continue
                        dd = [c[j] - h["foot"][j] for j in range(3)]
                        al = dot(dd, h["a"])
                        if math.sqrt(max(0.0, dot(dd, dd) - al * al)) < 0.01: cov = "hole"; break
                if cov is None and su == "Cylinder":
                    R = float(f.get("r") or 0)
                    cm = (dot(c, r), dot(c, u), dot(c, t))
                    if abs(abs(dot(a, t)) - 1) < 1e-6:
                        if any(abs(x - cm[0]) < 0.02 and abs(y - cm[1]) < 0.02 and abs(rr - R) < 0.02 for x, y, rr in arcs_feat):
                            cov = "contour"
                    elif abs(dot(a, t)) < 1e-6:
                        if any(abs(a_["R"] - R) < 0.02 and all(abs(cm[ax] - v) < 0.02 for ax, v in a_["cm"].items()) for a_ in parcs):
                            cov = "profile"
            elif su == "Plane" and f.get("normal"):
                n = f["normal"]; c = f.get("c") or [0.0, 0.0, 0.0]
                ax = next((j for j in range(3) if abs(abs(dot(n, fr[j])) - 1) < 1e-6), None)
                if _hole_face({"n": n, "c": c, "area": float(f.get("area") or 0)}, holes):
                    cov = "hole"
                elif ax is not None:
                    v = dot(c, fr[ax])
                    if any(abs(v - w) < 0.02 for w in pos[ax]): cov = "level"
                else:
                    b_ = f.get("bb_main") or [0, 0, 0, 0]
                    for p0, p1 in incl:
                        if b_[0] - 0.05 <= min(p0[0], p1[0]) and max(p0[0], p1[0]) <= b_[2] + 0.05 and \
                                b_[1] - 0.05 <= min(p0[1], p1[1]) and max(p0[1], p1[1]) <= b_[3] + 0.05:
                            cov = "contour"; break
            by[cov or "none"] = by.get(cov or "none", 0) + 1
            if cov is None:
                unc.append(nm)
                out.append({"feature": "S%d" % (i + 1), "kind": "face", "what": "%s %s" % (nm, su),
                            "reqs": [{"axis": "wall", "v": None, "pts": [], "alt": [],
                                      "what": "грань %s (%s%s) ничем на чертеже не задана" % (
                                          nm, su, (" R%s" % num(f["r"])) if f.get("r") else "")}]})
        self.report["faces_inventory"] = {"faces": len(faces), "by": by, "uncovered": unc}
        return out

    def _identical(self, C, out):
        from .eskd_fulldim import _sig, _rotate_to_lower_left
        self._groups = []
        self._dim_text = {}

        self._implied = [[], [], []]

        if not self.cfg.get("identical", True) or self.c("mode") == "full": return
        byf = {el["feature"]: el for el in out}
        sig = {}
        for f in C.get("features", []):
            if f.get("approx") or any(s_["type"] == "curve" for s_ in f["segs"]): continue
            g = dict(f); g["segs"] = _rotate_to_lower_left(f["segs"])
            sig.setdefault(_sig(g), []).append(f)
        for fs in sig.values():
            if len(fs) < 2: continue
            fs.sort(key=lambda f: (round(f["bb"][0], 3), round(f["bb"][1], 3)))
            refs = []
            for f in fs:
                rx = [s_["p"][0][0] for s_ in f["segs"] if s_["type"] == "line" and not s_.get("approx") and _const_axis(s_) == 0]
                ry = [s_["p"][0][1] for s_ in f["segs"] if s_["type"] == "line" and not s_.get("approx") and _const_axis(s_) == 1]
                refs.append((min(rx) if rx else None, min(ry) if ry else None))
            rep_ = byf["F%d" % fs[0]["id"]]
            for r_ in rep_["reqs"]:
                if r_["axis"] in (0, 1) and refs[0][r_["axis"]] is not None and KEY(r_["v"]) != KEY(refs[0][r_["axis"]]):
                    r_["anchor"] = refs[0][r_["axis"]]
            rep_["group_n"] = len(fs)
            for f, rf in zip(fs[1:], refs[1:]):
                el = byf["F%d" % f["id"]]
                keep, waived = [], []
                for r_ in el["reqs"]:
                    if r_["axis"] in (0, 1) and rf[r_["axis"]] is not None and KEY(r_["v"]) != KEY(rf[r_["axis"]]):
                        waived.append(r_)
                    elif r_["axis"] == "r":
                        waived.append(r_)
                    else:
                        keep.append(r_)
                el["reqs"] = keep; el["same_as"] = rep_["feature"]; el["waived"] = waived
                for r_ in waived:
                    ax_ = r_["axis"]
                    if ax_ not in (0, 1) or refs[0][ax_] is None: continue

                    a_r = refs[0][ax_]; b_r = r_["v"] - rf[ax_] + a_r
                    self._implied[ax_].append({"a": rf[ax_], "b": r_["v"], "rep": rep_["feature"], "copy": el["feature"],
                                               "kind": "copy", "conds": [(a_r, b_r)]})

            self._steps = getattr(self, "_steps", [])
            for ax in (0, 1):
                rows = {}
                for f, rf in zip(fs, refs):
                    if rf[ax] is None or rf[1 - ax] is None: continue
                    rows.setdefault(KEY(rf[1 - ax]), []).append((rf[ax], f))
                for row in rows.values():
                    row.sort(key=lambda t: t[0])
                    st = [row[i + 1][0] - row[i][0] for i in range(len(row) - 1)]
                    if len(row) < 3 or max(st) - min(st) > 0.01 or min(st) < 1e-3: continue

                    P = st[0]; n_ = len(row) - 1
                    v0 = row[0][0]

                    bz_ = self._bases3()[ax]
                    for r_ in byf["F%d" % row[0][1]["id"]]["reqs"]:
                        if r_["axis"] == ax and KEY(r_["v"]) == KEY(v0) and bz_ is not None and KEY(v0) != KEY(bz_):
                            r_["anchor"] = bz_
                    for i_, (cv, cf) in enumerate(row[1:], 1):
                        el_ = byf["F%d" % cf["id"]]
                        for r_ in list(el_["reqs"]):
                            if r_["axis"] != ax or KEY(r_["v"]) != KEY(cv): continue
                            if i_ == 1 or i_ == n_ or cf is fs[0]:
                                r_["anchor"] = v0
                                if i_ == n_:
                                    self._dim_text[(ax, KEY(v0), KEY(cv))] = "%d×%s=%s" % (n_, num(P), num(n_ * P))
                            else:
                                el_["reqs"].remove(r_)

                                self._implied[ax].append({"a": v0, "b": cv, "rep": rep_["feature"], "copy": el_["feature"], "kind": "row",
                                                          "conds": [(v0, row[1][0]), (v0, row[-1][0])]})
                                el_.setdefault("waived", []).append(dict(r_, why="равномерно с шагом %s, «%d×%s=%s» (ГОСТ 2.307 п. 5.48)" % (
                                    num(P), n_, num(P), num(n_ * P))))
                                el_.setdefault("same_as", rep_["feature"])
                    self._steps.append({"rep": rep_["feature"], "axis": AXIS_NAME[ax], "n": len(row), "step": round(P, 3),
                                        "record": "%d×%s=%s" % (n_, num(P), num(n_ * P))})
            self._groups.append({"rep": rep_["feature"], "n": len(fs), "kind": fs[0]["kind"], "bb": fs[0]["bb"],
                                 "copies": ["F%d" % f["id"] for f in fs[1:]]})

    @staticmethod
    def _arc_element(name, a_, kind, what):
        reqs = [{"axis": "r", "v": (a_["c"][0], a_["c"][1], a_["R"]), "pts": [], "alt": [], "arc": a_,
                 "what": "R%s (%s)" % (num(a_["R"]), VIEW_NAME.get(a_["view"], a_["view"]))}]
        for ax, v in a_["cm"].items():
            lo, hi = a_["rng"][ax]
            alt = [(w, None) for w in (v - a_["R"], v + a_["R"]) if lo - 0.01 <= w <= hi + 0.01]
            reqs.append({"axis": ax, "v": v, "pts": [], "alt": alt, "vpt": {a_["view"]: a_["c"]},
                         "what": "центр дуги R%s" % num(a_["R"])})
        return {"feature": name, "kind": kind, "what": what, "reqs": reqs}

    def _arc_on_blend(self, a_, eb):
        for e in eb:
            if e.get("kind") != "fillet": continue
            for f in e.get("faces", []):
                fb = f.get("bb_main"); fz = f.get("z") or [-1e9, 1e9]
                if not fb: continue
                rng_f = {0: (fb[0], fb[2]), 1: (fb[1], fb[3]), 2: (fz[0], fz[1])}
                if all(rng_f[ax][0] - 0.05 <= lo and hi <= rng_f[ax][1] + 0.05 for ax, (lo, hi) in a_["rng"].items()):
                    return True
        return False

    @staticmethod
    def _on_chamfer(u, eb):
        b = u.get("bb_main") or [0, 0, 0, 0]; z = u.get("z") or [0, 0]
        for i, e in enumerate(eb):
            if e.get("kind") != "chamfer": continue
            fs = e.get("faces", [])
            if fs and all((f.get("surf") or "") in SPLINE_SURF for f in fs): continue
            for f in fs:
                fb = f.get("bb_main"); fz = f.get("z") or [-1e9, 1e9]
                if fb and fb[0] - 0.05 <= b[0] and b[2] <= fb[2] + 0.05 and fb[1] - 0.05 <= b[1] and b[3] <= fb[3] + 0.05 \
                        and fz[0] - 0.05 <= z[0] and z[1] <= fz[1] + 0.05:
                    return i
        return None

    @staticmethod
    def _in_blend(u, eb, radius=False):
        b = u.get("bb_main") or [0, 0, 0, 0]; z = u.get("z") or [0, 0]
        for e in eb:
            if e.get("kind") != "fillet": continue
            for f in e.get("faces", []):
                fb = f.get("bb_main"); fz = f.get("z") or [-1e9, 1e9]
                if (fb and fb[0] - 0.05 <= b[2] and b[0] <= fb[2] + 0.05 and fb[1] - 0.05 <= b[3] and b[1] <= fb[3] + 0.05
                        and fz[0] - 0.05 <= z[1] and z[0] <= fz[1] + 0.05):
                    return float(e.get("r") or 0) if radius else True
        return None if radius else False

    def _blend_explained(self, i):
        eb = self.d.get("edges_blends") or []
        if not isinstance(eb, list) or i >= len(eb): return False
        names = set(f.get("final") for f in eb[i].get("faces", []) if f.get("final")) |             set(n for f in eb[i].get("faces", []) for n in (f.get("finals") or []))
        ex = set(u.get("face") for u in (self.d.get("contours") or {}).get("unsupported") or [] if u.get("explained_by_arc"))
        return bool(names) and names <= ex

    @staticmethod
    def _fillet_of_face(u, eb):
        nm = u.get("face")
        if not nm: return None
        for i, e in enumerate(eb):
            if e.get("kind") != "fillet" or e.get("hybrid"): continue
            if any(nm == f.get("final") or nm in (f.get("finals") or []) for f in e.get("faces", [])): return i
        return None

    def _bend_radii(self, tt):
        out = set()
        for t_ in tt or []:
            m_ = re.search(r"радиус\w* гиб\w*\s+([0-9]+(?:,[0-9]+)?)\s*мм", t_["text"] if isinstance(t_, dict) else str(t_))
            if m_:
                x_ = float(m_.group(1).replace(",", "."))
                out.add(KEY(x_))
                if getattr(self, "_sheet_s", None): out.add(KEY(x_ + self._sheet_s))
        return out

    def _profile_arcs(self):
        if "_parcs" in self.__dict__: return self._parcs
        out = []
        fr = self.d["frames"]; main = fr["main"]
        for vn in self.view_names():
            if vn == "main": continue
            v = self.d["views"][vn]
            amap = _ax_map(fr[vn], main)
            if None in amap: continue
            ends = self._end_circles(vn)
            for pl in v.get("vh", []) + v.get("vo", []):
                fc = _fit_circle(pl)
                if not fc: continue
                cx, cy, R, dev = fc
                if dev > 0.01 or R < 0.3: continue
                if any(math.hypot(cx - e[0][0], cy - e[0][1]) < 0.05 and any(abs(R - r) < 0.05 for r in e[1]) for e in ends): continue
                same = [a_ for a_ in out if a_["view"] == vn and KEY(a_["R"]) == KEY(R)
                        and KEY(a_["c"][0]) == KEY(cx) and KEY(a_["c"][1]) == KEY(cy)]
                if same:
                    a_ = same[0]; a_["pls"].append(pl)
                    for av in (0, 1):
                        ax, sg = amap[av]; vals = [sg * q[av] for q in pl]
                        lo, hi = a_["rng"][ax]; a_["rng"][ax] = (min(lo, min(vals)), max(hi, max(vals)))
                    continue
                cm, rng = {}, {}
                for av in (0, 1):
                    ax, sg = amap[av]
                    cm[ax] = sg * (cx, cy)[av]
                    vals = [sg * q[av] for q in pl]; rng[ax] = (min(vals), max(vals))
                out.append({"view": vn, "c": (cx, cy), "R": R, "pls": [pl], "cm": cm, "rng": rng})

        sizes = [float(e["size"]) for e in (self.d.get("edges_blends") or []) if isinstance(e, dict)
                 and e.get("kind") == "chamfer" and e.get("size")]
        if sizes:
            def is_edge(a_):
                for b_ in out:
                    if b_ is a_ or b_["view"] != a_["view"]: continue
                    if math.hypot(a_["c"][0] - b_["c"][0], a_["c"][1] - b_["c"][1]) > 0.05: continue
                    if any(abs(a_["R"] - b_["R"] - c_) < 0.05 for c_ in sizes):
                        return True
                return False
            out = [a_ for a_ in out if not is_edge(a_)]
        self._parcs = out
        return out

    @staticmethod
    def _arc_overlaps(a_, u):
        b = u.get("bb_main") or [0, 0, 0, 0]; z = u.get("z") or [0, 0]
        rng_u = {0: (b[0], b[2]), 1: (b[1], b[3]), 2: (z[0], z[1])}
        return all(rng_u[ax][0] - 0.05 <= hi and lo <= rng_u[ax][1] + 0.05 for ax, (lo, hi) in a_["rng"].items())

    def _radius_tt(self, items):
        if self.c("mode") == "full": return [], set()
        cnt = {}
        for el in self._elements():
            for r_ in el["reqs"]:
                if r_["axis"] == "r" and not r_.get("arc") and _rounds_corner(el.get("segs") or [], r_["seg"]):
                    cnt[KEY(r_["v"][2])] = cnt.get(KEY(r_["v"][2]), 0) + 1
        given = set()
        for it in items:
            s_ = it["text"] if isinstance(it, dict) else it
            m_ = re.search(r"(?:Неуказанные радиусы|Радиусы скруглений)\s+(\d+(?:,\d+)?)\s*мм", s_)
            if m_: given.add(KEY(float(m_.group(1).replace(",", "."))))
        eb = self.d.get("edges_blends") or []
        fil = [e for e in (eb if isinstance(eb, list) else []) if e.get("kind") == "fillet" and e.get("r")]

        bend = None
        for it in items:
            m_ = re.search(r"радиус\w* гиб\w*\s+(\d+(?:,\d+)?)\s*мм", it["text"] if isinstance(it, dict) else it)
            if m_: bend = float(m_.group(1).replace(",", "."))
        if bend is not None:
            inner = [e for e in fil if abs(e["r"] - bend) < 1e-6]
            fil = [e for e in fil if e not in inner and not any(int(e.get("n_edges") or 1) == int(i_.get("n_edges") or 1)
                                                               and e["r"] > bend for i_ in inner)]
        if not cnt:
            for e in fil:
                cnt[KEY(e["r"])] = cnt.get(KEY(e["r"]), 0) + int(e.get("n_edges") or 1)
        if given or not cnt: return [], given
        r0 = max(cnt, key=lambda q: (cnt[q], q))

        other = sorted(set(KEY(e["r"]) for e in fil if not e.get("hybrid") and KEY(e["r"]) != r0))
        txt = "Неуказанные радиусы %s мм" % num(r0 / 100.0)
        if other:
            txt += ", кроме скруглений рёбер %s — по электронной модели детали" % ", ".join("R" + num(q / 100.0) for q in other)
        return [{"text": txt + ".", "group": "dims"}], {r0}

    def _images(self, V, secs, VG):
        fr = self.d["frames"]; tm = fr["main"][2]
        out = [("main", fr["main"], VG["main"], True)]
        ss = [(s["key"], s["frame"], VG[s["key"]], abs(abs(dot(s["frame"][2], tm)) - 1) < 1e-6) for s in secs if s["key"] in VG]
        xv = [(vn, fr[vn], VG[vn], abs(abs(dot(fr[vn][2], tm)) - 1) < 1e-6) for xs in getattr(self, "_x_sheets", [])
              for vn in xs["views"] if vn in VG]
        out += [x for x in ss if x[3]] + [x for x in xv if x[3]] + [x for x in ss if not x[3]] + [x for x in xv if not x[3]]
        out += [(vn, fr[vn], VG[vn], False) for vn in V if vn != "main"]
        return out

    def _img_pt(self, frame, p):
        am = _ax_map(frame, self.d["frames"]["main"])
        return tuple(sg * p[ax] for ax, sg in am)

    @staticmethod
    def _vis_line(g, av, val):
        return [(a, b) for a, b in g.on_line(av, val) if math.hypot(b[0] - a[0], b[1] - a[1]) >= 0.3]

    @staticmethod
    def _on_vis(g, q, tol=0.05):
        for a, b in g.segs:
            dx, dy = b[0] - a[0], b[1] - a[1]; L2 = dx * dx + dy * dy
            t_ = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / L2))
            if math.hypot(a[0] + t_ * dx - q[0], a[1] + t_ * dy - q[1]) <= tol: return True
        return False

    def _plan_features(self, V, secs, VG, plan, only_vpt=False):
        fr = self.d["frames"]; main = fr["main"]
        bases = self._bases3()
        self._centre_ext = []
        uf = [_UF(), _UF(), _UF()]
        for q in plan["dims"] + plan["chain"]:
            if q.get("def"): uf[q["def"][0]].link(q["def"][1], q["def"][2])
        for ax_w, a_w, b_w in self._sheet_walls(): uf[ax_w].link(a_w, b_w)

        self._elements()
        imp = getattr(self, "_implied", [[], [], []])

        implied = [set(KEY(L["b"]) for L in imp[ax_] if not any(KEY(c) == KEY(L["a"]) and KEY(d) == KEY(L["b"]) for c, d in L["conds"]))
                   for ax_ in (0, 1, 2)]

        def isdef(ax, v):
            if bases[ax] is None: return False
            _implied_close(uf[ax], imp[ax])
            return uf[ax].same(v, bases[ax])

        todo = []

        owners = ({}, {}, {})
        for el in self._elements() + self._hole_reqs():
            for r_ in el["reqs"]:
                if r_["axis"] not in (0, 1, 2): continue
                for v_ in [r_["v"]] + [w for w, p in r_["alt"]]:
                    owners[r_["axis"]].setdefault(KEY(v_), set()).add(el["feature"])
                if only_vpt and r_.get("vpt") is None: continue
                cands = [(r_["v"], None)] + [(v, p) for v, p in r_["alt"]]
                todo.append((el, r_, cands))
        segs_of = {el["feature"]: el.get("segs") or [] for el in self._elements()}
        kind_of = {el["feature"]: el.get("kind") for el in self._elements()}
        polys = {}

        def poly(fe):
            if fe not in polys:
                pl = []
                for s_ in segs_of.get(fe, []):
                    if s_["type"] == "arc":
                        n_ = max(2, int(abs(s_["sweep"]) / 10))
                        pl += [(s_["c"][0] + s_["r"] * math.cos(math.radians(s_["a0"] + s_["sweep"] * i / n_)),
                                s_["c"][1] + s_["r"] * math.sin(math.radians(s_["a0"] + s_["sweep"] * i / n_))) for i in range(n_)]
                    elif s_.get("pts"): pl += [tuple(q) for q in s_["pts"][:-1]]
                    else: pl.append(tuple(s_["p"][0]))
                polys[fe] = pl
            return polys[fe]

        VOID = ("through", "pocket", "cavity")
        z_of = {el["feature"]: tuple(KEY(z) for z in el["z"]) for el in self._elements() if el.get("segs") and el.get("z")}

        def facing(fes, ax, v, w):
            o = 1 - ax
            lines = [s_ for fe in fes for s_ in segs_of.get(fe, []) if s_["type"] == "line" and not s_.get("approx") and _const_axis(s_) == ax]
            span = lambda s_: sorted((s_["p"][0][o], s_["p"][1][o]))
            at = lambda u: [span(s_) for s_ in lines if abs(s_["p"][0][ax] - u) < 1e-3]
            lo_v, hi_v = sorted((v, w))
            between = [(s_["p"][0][ax], span(s_)) for s_ in lines if lo_v + 1e-3 < s_["p"][0][ax] < hi_v - 1e-3]
            for a0, a1 in at(v):
                for b0, b1 in at(w):
                    lo, hi = max(a0, b0), min(a1, b1)
                    if hi - lo < 0.5: continue
                    if any(min(hi, c1) - max(lo, c0) > 1e-3 for u, (c0, c1) in between): continue
                    m_ = [0.0, 0.0]; m_[ax] = (v + w) / 2; m_[o] = (lo + hi) / 2
                    ins = [(_inside(poly(fe), tuple(m_)), kind_of.get(fe) in VOID) for fe in fes if len(poly(fe)) >= 3]
                    if not ins: continue

                    if any(i_ and vd for i_, vd in ins) or not any(i_ and not vd for i_, vd in ins): return True
            return False

        def own_ok(ax, v, w):
            if KEY(w) == KEY(bases[ax]): return True
            fv, fw = owners[ax].get(KEY(v), set()), owners[ax].get(KEY(w), set())
            if ax == 2: return bool(fv & fw)
            if any(facing([fe], ax, v, w) for fe in fv & fw): return True

            for f1 in fv:
                for f2 in fw:
                    if f1 == f2 or kind_of.get(f1) in VOID or kind_of.get(f2) in VOID or f1 not in z_of or z_of.get(f1) != z_of.get(f2):
                        continue
                    lvl = [fe for fe, z in z_of.items() if z == z_of[f1] and kind_of.get(fe) not in VOID]
                    if facing(lvl, ax, v, w): return True
            return False
        self._off_base = []
        bm_ = self.d["views"]["main"]["bb"]; lv_ = self._levels()
        extremes = [(bm_[0], bm_[2]), (bm_[1], bm_[3]), ((lv_[0], lv_[-1]) if lv_ else ())]
        out = []
        centres = self._centres = set()
        self._centre_pts = {}
        images = self._images(V, secs, VG)
        drop = set(str(x) for x in (self.c("_debug_drop_dims") or []))
        load = {}
        centre_done = set()
        drawn_ext = set()
        own_rng = {}
        hole_vals = {}
        for el_h in self._hole_reqs():
            for r_h in el_h["reqs"]:
                hole_vals.setdefault(("main", r_h["axis"]), set()).add(KEY(r_h["v"]))
        origin = self._dim_origin = {}
        apex_pts = set()
        for key, frame, g, is_plan in images:
            amap = _ax_map(frame, main)
            for av in (0, 1):
                if amap[av] is None: continue
                ax, sg = amap[av]
                if bases[ax] is None: continue
                vals = {}
                explicit = set()

                put = lambda v_, rec: vals.__setitem__(KEY(v_), rec) if (KEY(v_) not in vals or (vals[KEY(v_)][2] is None and rec[2] is not None and len(vals[KEY(v_)]) == 3)) else None
                for el, r_, cands in todo:
                    if r_["axis"] != ax: continue
                    if r_.get("apex") is not None:
                        if key in r_["apex"] and not any(isdef(ax, v) for v, p in cands):
                            q_ = tuple(r_["apex"][key])
                            vals.setdefault(KEY(r_["v"]), (r_["v"], q_, r_.get("anchor")))
                            apex_pts.add((key, KEY(q_[0]), KEY(q_[1])))
                        continue
                    cpt = r_["vpt"].get(key) if r_.get("vpt") is not None else None
                    if any(isdef(ax, v) for v, p in cands):
                        if cpt is None or (key, KEY(r_["v"])) in centre_done or self._on_vis(g, tuple(cpt)): continue

                        fl = g.on_line(av, cpt[av])
                        if fl:
                            end = min((p_ for s_ in fl for p_ in s_), key=lambda p_: abs(p_[1 - av] - cpt[1 - av]))
                            self._centre_ext.append({"view": key, "a": tuple(end), "b": tuple(cpt)})
                            continue
                        explicit.add(KEY(r_["v"]))
                    if r_.get("vpt") is not None:
                        if key in r_["vpt"]: vals.setdefault(KEY(r_["v"]), (r_["v"], tuple(r_["vpt"][key]), None))
                        continue
                    is_c = r_["what"].startswith("центр")
                    for v, p in (cands[1:] + cands[:1] if is_c else cands):
                        if p is not None and is_plan:
                            q = self._img_pt(frame, p)
                            if self._on_vis(g, q) and self._own_point_seen(g, frame, el, p):
                                put(v, (v, q, r_.get("anchor")))
                                if KEY(v) in (r_.get("cut_apex") or ()):
                                    origin[(key, ax, KEY(v))] = ("вершина дуги %s срезана другим элементом — размер до конца "
                                                                 "остатка касательной кромки" % r_["what"].replace("центр дуги ", ""))
                                break
                        elif is_c and p is None:
                            sgm = r_.get("seg")
                            if not is_plan or not sgm or sgm.get("type") != "arc": continue
                            am_ = math.radians(sgm["a0"] + sgm["sweep"] / 2)
                            mpt = (sgm["c"][0] + sgm["r"] * math.cos(am_), sgm["c"][1] + sgm["r"] * math.sin(am_))
                            if self._on_vis(g, self._img_pt(frame, mpt)):
                                vals.setdefault(KEY(v), (v, self._img_pt(frame, sgm["c"]), None, True)); break
                        elif (p is None or not is_plan) and self._vis_line(g, av, sg * v) and (
                                ax != 2 or self._level_seen(key, v)):
                            rng_ = self._own_range(g, frame, el, r_, v, av, sg)
                            if rng_ is False: continue
                            if rng_ is not None: own_rng[(key, av, KEY(v))] = rng_
                            put(v, (v, None, r_.get("anchor"))); break
                if not vals: continue

                o = 1 - av; bbv = g.bb
                kp_ = self.cfg.get("min_scale") or 1.0
                size_al = max(1.0, bbv[2 + av] - bbv[av]); size_o = max(1.0, bbv[2 + o] - bbv[o])
                sides = (("r", True), ("l", False)) if av == 1 else (("t", True), ("b", False))
                if key == "main": pref = {"t": 0, "r": 0, "b": 0.3, "l": 0.3}
                else: pref = {"t": 0, "r": 0, "b": 0, "l": 0}
                pcache = {}

                hcirc = []
                for h_ in self.d.get("holes", []):
                    if abs(abs(dot(h_["a"], frame[2])) - 1) > 1e-6: continue
                    rr_ = max([s_.get("d", 0) for s_ in h_["segs"]] + [dd for s_ in h_["segs"] for tt, dd in s_.get("ends", [])]) / 2
                    if rr_ > 0: hcirc.append((dot(h_["foot"], frame[0]), dot(h_["foot"], frame[1]), rr_))

                def pcost(val, mx, q=None):
                    ck_ = (KEY(val), mx, q is not None)
                    if ck_ in pcache: return pcache[ck_]
                    pp = tuple(q) if q is not None else g.ext_point(av, sg * val, mx)
                    if pp is None: pcache[ck_] = (None, 0); return pcache[ck_]
                    if q is not None: pp = list(pp); pp[av] = sg * val; pp = tuple(pp)
                    elif (key, av, KEY(val)) in own_rng:
                        pp = g.ext_point(av, sg * val, mx, rng=own_rng[(key, av, KEY(val))]) or pp
                    edge = (bbv[2] if mx else bbv[0]) if av == 1 else (bbv[3] if mx else bbv[1])
                    far = list(pp); far[o] = edge + (5 if mx else -5)

                    c_ = 1.0 * g.n_crosses(pp, tuple(far), skip_line=(av, sg * val))
                    lo_o, hi_o = sorted((pp[o], far[o]))
                    c_ += 2.0 * sum(1 for hx_, hy_, hr_ in hcirc if abs((hx_, hy_)[av] - pp[av]) < hr_ + 1.0 / kp_
                                    and lo_o < (hx_, hy_)[o] < hi_o)
                    c_ += 10.0 * abs(far[o] - pp[o]) / size_o
                    pcache[ck_] = (pp, c_)
                    return pcache[ck_]
                base_vis = self._vis_line(g, av, sg * bases[ax])
                defd = set(k_ / 100.0 for k_ in uf[ax].p if isdef(ax, k_ / 100.0) and self._vis_line(g, av, sg * k_ / 100.0))
                if base_vis: defd.add(bases[ax])
                if not defd: continue
                order = sorted(vals.items(), key=lambda it: (it[1][2] is not None, abs(it[1][0] - bases[ax])))

                for strict, (kv, val_) in [(True, x) for x in order] + [(False, x) for x in order]:
                    v, q, own = val_[:3]; centre_pt = len(val_) > 3
                    if isdef(ax, v) and (KEY(v) not in explicit or (key, KEY(v)) in centre_done): continue
                    if KEY(v) in implied[ax] and KEY(v) not in explicit: continue
                    ok_ = [w for w in defd if own_ok(ax, v, w)]
                    if not self.c("chain"): ok_ = [w for w in ok_ if KEY(w) == KEY(bases[ax])]
                    if own is not None and isdef(ax, own) and self._vis_line(g, av, sg * own): ancs = [own]
                    elif ok_: ancs = sorted(ok_, key=lambda w: abs(w - v))[:8]
                    elif strict: continue
                    else:
                        outer = [w for w in defd if any(abs(w - e_) < 1e-6 for e_ in extremes[ax])]
                        ancs = sorted(outer or defd, key=lambda w: abs(w - v))[:1]
                        if not outer:
                            self._off_base.append({"view": key, "axis": AXIS_NAME[ax], "value": round(v, 3), "anchor": round(ancs[0], 3),
                                                   "base_on_image": bool(base_vis)})

                    ins = self._inside_between(g, av, sg, v, ancs, q) if (q is None and self.c("inside_dims")
                                                                          and not str(key).startswith("sec:")) else None
                    if ins:
                        lo_i, hi_i = sorted((ins[0], v))
                        here_ = [x_[0] for x_ in vals.values()] + [d_["def"][2] for d_ in out if d_.get("view") == key
                                                                   and d_.get("def") and d_["def"][0] == ax]
                        if any(lo_i + 1e-6 < w < hi_i - 1e-6 for w in here_): ins = None
                    if ins and _inside_clash(ins[1], ins[2], av, [(d_["pb"], d_["pl"]) for d_ in out + list(plan.get("chain", []))
                                                                       if d_.get("inside") and d_.get("view") == key]):
                        ins = None
                    if ins:
                        anc, pv, pa, om = ins
                        txt = getattr(self, "_dim_text", {}).get((ax, KEY(anc), KEY(v))) or num(abs(v - anc))
                        if txt in drop:
                            drop.discard(txt); uf[ax].link(v, anc); defd.add(v); continue
                        out.append({"view": key, "inside": True, "axis": av, "pl": pv, "pb": pa, "om": om, "txt": txt,
                                    "span": abs(v - anc), "def": (ax, anc, v), "side": "i", "explicit": KEY(v) in explicit})
                        uf[ax].link(v, anc); defd.add(v)
                        continue
                    lines_here = [w for w in defd] + [x_[0] for x_ in vals.values()]

                    def room(a1, a2):
                        lo_, hi_ = sorted((a1, a2))
                        tw_ = _ProbeSheet().twidth(num(hi_ - lo_) + "*", 3.5) / kp_
                        if (hi_ - lo_) >= tw_ + 2.0 / kp_: return True
                        need = (3.5 + 1.0 + 1.0) / kp_ + tw_
                        return (not any(hi_ + 1e-6 < w_ <= hi_ + need for w_ in lines_here)
                                or not any(lo_ - need <= w_ < lo_ - 1e-6 for w_ in lines_here))
                    best = None
                    for anc in ancs:
                        if KEY(anc) == KEY(v): continue
                        for sd, mx in sides:
                            pv, cv = pcost(v, mx, q)
                            pa, ca = pcost(anc, mx)
                            if (key, sd, KEY(anc)) in drawn_ext: ca = 0.0
                            if pv is None or pa is None: continue
                            edge = (bbv[2] if mx else bbv[0]) if av == 1 else (bbv[3] if mx else bbv[1])
                            cost = cv + ca + 3.0 * abs(v - anc) / size_al - (0.3 if KEY(anc) == KEY(bases[ax]) else 0.0)

                            if KEY(anc) != KEY(bases[ax]):
                                cost += (-1.5 if strict else 0.0) if room(v, anc) else 3.0

                            if abs(v - anc) * kp_ < _ProbeSheet().twidth(num(abs(v - anc)) + "*", 3.5) + 2: cost += 0.6
                            cost += pref[sd] + 0.05 * load.get((key, sd), 0)
                            if best is None or cost < best[0]: best = (cost, sd, mx, pv, pa, edge, anc)
                    if best is None: continue
                    cost, sd, mx, pv, pa, edge, anc = best
                    txt = getattr(self, "_dim_text", {}).get((ax, KEY(anc), KEY(v))) or num(abs(v - anc))
                    if txt in drop:
                        drop.discard(txt); uf[ax].link(v, anc)
                        if self._vis_line(g, av, sg * v): defd.add(v)
                        continue
                    is_hole = KEY(v) in hole_vals.get((key, ax), set())
                    if q is not None and (not is_plan or centre_pt) and not is_hole and (key, KEY(q[0]), KEY(q[1])) not in apex_pts:
                        centres.add((key, KEY(q[0]), KEY(q[1])))
                    if centre_pt and not is_hole: self._centre_pts[(key, KEY(q[0]), KEY(q[1]))] = q
                    load[(key, sd)] = load.get((key, sd), 0) + 1
                    drawn_ext.update({(key, sd, KEY(v)), (key, sd, KEY(anc))})
                    out.append({"view": key, "side": sd, "axis": av, "mx": mx, "pl": pv, "pb": pa, "edge": edge,
                                "off": 10, "txt": txt, "span": abs(v - anc), "def": (ax, anc, v), "crossing": cost >= 10,
                                "explicit": KEY(v) in explicit, "ted": is_hole})
                    uf[ax].link(v, anc)
                    if KEY(v) in explicit: centre_done.add((key, KEY(v)))
                    if self._vis_line(g, av, sg * v) or q is not None: defd.add(v)
        self._unplaced = [(el, r_) for el, r_, cands in todo if not any(isdef(r_["axis"], v) for v, p in cands)]
        return out

    def _full_trace_sides(self):
        if self.c("mode") != "full": return set()
        mine = set(x.get("name") for x in (self.c("sections") or []))
        out = set()
        for nm, sd_ in (self.d.get("sections") or {}).items():
            tr = (sd_.get("trace") or {}).get("main") if isinstance(sd_, dict) else None
            if nm in mine or not tr: continue
            (x0_, y0_), (x1_, y1_) = tr
            out |= {"l", "r"} if abs(x1_ - x0_) >= abs(y1_ - y0_) else {"t", "b"}
        return out

    def _sheet_walls(self):
        s_ = getattr(self, "_sheet_s", None)
        if not s_: return []
        if getattr(self, "_walls_cache", None) is not None and self._walls_cache[0] == s_: return self._walls_cache[1]
        fr = self.d["frames"]["main"]
        fs = [f for f in self.d.get("faces") or [] if f.get("surf") == "Plane" and f.get("normal") and f.get("bb_main") and f.get("z")]
        rng = lambda f: {0: (f["bb_main"][0], f["bb_main"][2]), 1: (f["bb_main"][1], f["bb_main"][3]), 2: (f["z"][0], f["z"][1])}
        out = set()
        for i, f in enumerate(fs):
            for g in fs[i + 1:]:
                if dot(f["normal"], g["normal"]) > -1 + 1e-6: continue
                for ax in (0, 1, 2):
                    if abs(abs(dot(f["normal"], fr[ax])) - 1) > 1e-6: continue
                    a, b = dot(f["c"], fr[ax]), dot(g["c"], fr[ax])
                    if abs(abs(a - b) - s_) > 1e-3: continue
                    lo = f if a < b else g
                    if dot(lo["normal"], fr[ax]) > 0: continue
                    rf, rg = rng(f), rng(g)
                    if all(min(rf[j][1], rg[j][1]) - max(rf[j][0], rg[j][0]) > 0.01 for j in (0, 1, 2) if j != ax):
                        out.add((ax, round(min(a, b), 4), round(max(a, b), 4)))
        self._walls_cache = (s_, sorted(out))
        return self._walls_cache[1]

    def _closed_chains(self, plan):
        imp = getattr(self, "_implied", [[], [], []])
        qs = [q for q in plan["dims"] + plan["chain"] + plan.get("fdims", [])
              if q.get("def") and not q.get("explicit") and KEY(q["def"][1]) != KEY(q["def"][2])]
        out = []
        for i_, q in enumerate(qs):
            ax, a, b = q["def"]
            uf = _UF()
            for j_, q2 in enumerate(qs):
                if j_ != i_ and q2["def"][0] == ax: uf.link(q2["def"][1], q2["def"][2])
            for ax_w, a_w, b_w in self._sheet_walls():
                if ax_w == ax: uf.link(a_w, b_w)
            via = _implied_close(uf, imp[ax])
            if uf.same(a, b):
                out.append({"txt": q.get("txt"), "axis": AXIS_NAME[ax], "view": q.get("view"), "a": round(a, 3), "b": round(b, 3),
                            "via_identical": bool(via)})
        return out

    def _inside_between(self, g, av, sg, v, ancs, q):
        kp = self.cfg.get("min_scale") or 1.0
        o = 1 - av
        sv = self._vis_line(g, av, sg * v)
        if not sv: return None
        key_ = next((kk for kk, vv in getattr(self, "VG", {}).items() if vv is g), None)
        holes_ = [(c_, rs) for c_, rs in self._end_circles(key_) if rs] if key_ in self.d["views"] and key_ in self.d["frames"] else []
        for anc in ancs:
            if KEY(anc) == KEY(v): continue
            sa = self._vis_line(g, av, sg * anc)
            if not sa: continue
            tw = _ProbeSheet().twidth(num(abs(v - anc)) + "*", 3.5)
            if abs(v - anc) * kp < tw + 2.5: continue
            arrows_out = abs(v - anc) * kp < tw + 2 * 3.5 + 2
            for s1 in sv:
                lo1, hi1 = sorted((s1[0][o], s1[1][o]))
                for s2 in sa:
                    lo2, hi2 = sorted((s2[0][o], s2[1][o]))
                    lo, hi = max(lo1, lo2), min(hi1, hi2)
                    if hi - lo < 6.0 / kp: continue
                    for f in (0.5, 0.35, 0.65):
                        om = lo + (hi - lo) * f
                        A = [0.0, 0.0]; A[av] = sg * v; A[o] = om
                        B = [0.0, 0.0]; B[av] = sg * anc; B[o] = om
                        if arrows_out:
                            d_ = 1 if A[av] > B[av] else -1
                            A2 = list(A); B2 = list(B); A2[av] += d_ * (3.5 + 2.5) / kp; B2[av] -= d_ * (3.5 + 2.5) / kp
                            if any(_seg_cross(tuple(A), tuple(A2), c_, d2) and 1e-3 < _seg_cross(tuple(A), tuple(A2), c_, d2)[0] for c_, d2 in g.segs + g.hsegs + g.tsegs):
                                continue
                            if any(_seg_cross(tuple(B), tuple(B2), c_, d2) and 1e-3 < _seg_cross(tuple(B), tuple(B2), c_, d2)[0] for c_, d2 in g.segs + g.hsegs + g.tsegs):
                                continue
                        mid = (A[av] + B[av]) / 2

                        side = -1 if av == 1 else 1
                        n0 = om + side * 1.0 / kp; n1 = om + side * (1.0 + 3.5 + 1.0) / kp
                        box = [0.0, 0.0, 0.0, 0.0]
                        box[av] = mid - (tw / 2 + 1.0) / kp; box[av + 2] = mid + (tw / 2 + 1.0) / kp
                        box[o] = min(n0, n1); box[o + 2] = max(n0, n1)

                        cut = False
                        for c_, d_ in g.segs + g.hsegs + g.tsegs:
                            r = _seg_cross(tuple(A), tuple(B), c_, d_)
                            if r and 1e-3 < r[0] < 1 - 1e-3: cut = True; break
                            if seg_hits_box(c_, d_, tuple(box)): cut = True; break

                        if not cut:
                            for (hx, hy), rs in holes_:
                                rr = max(rs) + 7.0 / kp
                                if _seg_box_dist(tuple(A), tuple(B), (hx, hy)) < rr or                                         (box[0] - rr < hx < box[2] + rr and box[1] - rr < hy < box[3] + rr):
                                    cut = True; break
                        if not cut: return anc, tuple(A), tuple(B), om
        return None

    def _assign_offsets(self, plan):
        shift = getattr(self, "_shift", {})
        groups = {}
        for q in plan["dims"]:
            groups.setdefault((q["view"], q["side"]), []).append(q)
        for q in plan["chain"] + plan.get("fdims", []):
            if q.get("inside"): continue
            groups.setdefault((q["view"], q["side"]), []).append(q)
        m = self.margins
        for (vn, sd), lst in groups.items():
            lst.sort(key=lambda q: round(q["span"], 3))
            start = 10 + shift.get((vn, sd), 0)
            om = self.c("ordinate_min")
            fd = [q for q in lst if q.get("txt") is not None and q.get("def") and "edge" in q and "L" not in q]
            if om and len(fd) >= om and len(fd) == len(lst) and len(set((q["def"][0], KEY(q["def"][1])) for q in fd)) == 1:
                kp_ = self.cfg.get("min_scale") or 1.0
                ext_ = [self._dim_extent(q) for q in lst]
                lo_, hi_ = min(e_[2] for e_ in ext_), max(e_[3] for e_ in ext_)
                for z0, z1, depth in getattr(self, "_cut_zones", {}).get((vn, sd), []):
                    if lo_ < z1 + 1.0 / kp_ and z0 < hi_ + 1.0 / kp_: start = max(start, depth + self.CUT_DIM_CLEAR)
                for q in lst: q["off"] = start; q["ordinate"] = True
                tw = max(_ProbeSheet().twidth(q["txt"] + "*", 3.5) for q in lst)
                if vn in m: m[vn][sd] = max(m[vn][sd], start + 0.8 + 2 * tw + 2 + 3)
                continue
            nlev = self._pack_levels(lst, start)
            if vn in m:
                need = start + 8 * (nlev - 1) + 7
                m[vn][sd] = max(m[vn][sd], need)
        self._corner_pass(groups)

    def _dim_geom(self, q, ta=None):
        kp = self.cfg.get("min_scale") or 1.0
        ta = ta or q.get("text_at", "max")
        a, b, lo, hi = self._dim_extent(q, ta)
        if "pl" in q:
            av = q["axis"]; mx = q["mx"]; edge = q["edge"]; pts = (q["pl"], q["pb"])
        else:
            av = 0 if q["h"] else 1; mx = q["side"] in ("t", "r"); edge = q["pos"]; pts = (q["p1"], q["p2"])
        sg = 1 if mx else -1
        pos = edge + sg * q["off"] / kp
        o = 1 - av
        P = lambda along, cross: (along, cross) if av == 0 else (cross, along)
        segs = [(P(lo, pos), P(hi, pos))]
        for pt in pts:
            segs.append((P(pt[av], pt[o]), P(pt[av], pos + sg * 2.0 / kp)))
        txt = (q.get("txt") or (num(abs(q["L"] - q["base"])) if "L" in q else "")) + "*"
        tw = _ProbeSheet().twidth(txt, 3.5) / kp; h = 3.5 / kp
        if (lo, hi) == (a, b) or (b - a) * kp >= tw * kp + 2:
            t0 = (q["text_c"] if q.get("text_c") is not None else (a + b) / 2) - tw / 2
        elif ta == "min": t0 = a - (3.5 + 1.0) / kp - tw
        else: t0 = b + (3.5 + 1.0) / kp
        c0 = pos + 1.0 / kp if av == 0 else pos - 1.0 / kp - h
        box = (t0, c0, t0 + tw, c0 + h) if av == 0 else (c0, t0, c0 + h, t0 + tw)
        return segs, box

    def _cut_zone_hit(self, q, sd):
        zones = getattr(self, "_cut_zones", {}).get((q["view"], sd))
        if not zones or q.get("off") is None: return False
        kp = self.cfg.get("min_scale") or 1.0
        ta = q.get("text_at", "max")
        a, b, lo, hi = self._dim_extent(q, ta)
        box = self._dim_geom(q, ta)[1]
        av = (q["axis"] if "pl" in q else (0 if q["h"] else 1))
        lo, hi = min(lo, box[av]), max(hi, box[av + 2])
        g = 1.0 / kp
        return any(lo < z1 + g and z0 < hi + g and q["off"] < depth + self.CUT_DIM_CLEAR - 1e-6 for z0, z1, depth in zones)

    def _corner_pass(self, groups):
        kp = self.cfg.get("min_scale") or 1.0
        cl = NUM_CLEAR / kp
        byview = {}
        for (vn, sd), lst in groups.items():
            for q in lst:
                if q.get("ordinate"): continue
                byview.setdefault(vn, []).append((sd, q))
        for vn, items in byview.items():
            geo = {id(q): self._dim_geom(q) for sd, q in items}

            def hits(q, sd, box):
                eb = (box[0] - cl, box[1] - cl, box[2] + cl, box[3] + cl)
                n = 0
                for sd2, q2 in items:
                    if q2 is q: continue
                    segs2, box2 = geo[id(q2)]
                    if boxes_overlap(eb, box2): n += 1
                    n += sum(1 for p_, q_ in segs2 if seg_hits_box(p_, q_, eb))
                return n
            def score(q, sd, g_):
                segs1, box1 = g_
                n = hits(q, sd, box1)
                if self._cut_zone_hit(q, sd): n += 5

                a1, b1, lo1, hi1 = self._dim_extent(q, q.get("text_at", "max"))
                for sd2, q2 in items:
                    if q2 is q or sd2 != sd or abs(q2["off"] - q["off"]) > 1e-6: continue
                    a2, b2, lo2, hi2 = self._dim_extent(q2, q2.get("text_at", "max"))
                    touch = (lo1, hi1) == (a1, b1) and (lo2, hi2) == (a2, b2) and (abs(a1 - b2) < 1e-6 or abs(b1 - a2) < 1e-6)
                    if not touch and lo1 < hi2 + cl and lo2 < hi1 + cl: n += 2
                for sd2, q2 in items:
                    if q2 is q: continue
                    b2 = geo[id(q2)][1]
                    eb2 = (b2[0] - cl, b2[1] - cl, b2[2] + cl, b2[3] + cl)
                    n += sum(1 for p_, r_ in segs1 if seg_hits_box(p_, r_, eb2))
                return n

            for _ in range(4):
                changed = False
                for sd, q in items:
                    n0 = score(q, sd, geo[id(q)])
                    if not n0: continue
                    offs = sorted(set(q2["off"] for sd2, q2 in items if sd2 == sd))
                    offs.append(offs[-1] + 8)
                    a, b, lo, hi = self._dim_extent(q, "max")
                    tas = ["max"] if (lo, hi) == (a, b) else ["max", "min"]
                    off0, ta0, tc0 = q["off"], q.get("text_at", "max"), q.get("text_c")
                    best = (n0, off0, ta0, tc0)

                    txt_ = (q.get("txt") or (num(abs(q["L"] - q["base"])) if "L" in q else "")) + "*"
                    tw_ = _ProbeSheet().twidth(txt_, 3.5) / kp
                    tcs = [None]
                    if (b - a) * kp >= tw_ * kp + 2:
                        xs_ = [x for sd2, q2 in items if q2 is not q
                               for x in (self._dim_extent(q2)[0], self._dim_extent(q2)[1]) if a < x < b]
                        inner = 3.5 / kp if (lo, hi) == (a, b) else 0.5 / kp
                        for x in xs_:
                            for c_ in (x - tw_ / 2 - 1.3 / kp, x + tw_ / 2 + 1.3 / kp):
                                if a + inner + tw_ / 2 <= c_ <= b - inner - tw_ / 2: tcs.append(c_)
                    for off_ in offs:
                        for ta in tas:
                            for tc in tcs:
                                q["off"] = off_; q["text_at"] = ta; q["text_c"] = tc
                                n1 = score(q, sd, self._dim_geom(q, ta)) + (0.01 if (off_, ta, tc) != (off0, ta0, tc0) else 0)
                                if n1 < best[0]: best = (n1, off_, ta, tc)
                    q["off"], q["text_at"], q["text_c"] = best[1], best[2], best[3]
                    geo[id(q)] = self._dim_geom(q)
                    if (best[1], best[2], best[3]) != (off0, ta0, tc0):
                        changed = True
                        if vn in self.margins: self.margins[vn][sd] = max(self.margins[vn][sd], best[1] + 7)
                if not changed: break

            for sd, q in items:
                if not score(q, sd, geo[id(q)]): continue
                s1 = (q["off"], q.get("text_at", "max"), q.get("text_c"))
                offs = sorted(set(q2["off"] for sd2, q2 in items if sd2 == sd)); offs.append(offs[-1] + 8)
                a, b, lo, hi = self._dim_extent(q, "max")
                done = False
                for off_ in offs:
                    for ta in (["max"] if (lo, hi) == (a, b) else ["max", "min"]):
                        q["off"], q["text_at"], q["text_c"] = off_, ta, None
                        g1 = self._dim_geom(q, ta)
                        crossed = [(sd2, q2) for sd2, q2 in items if q2 is not q and any(
                            seg_hits_box(p_, r_, (geo[id(q2)][1][0] - cl, geo[id(q2)][1][1] - cl, geo[id(q2)][1][2] + cl,
                                                  geo[id(q2)][1][3] + cl)) for p_, r_ in g1[0])]
                        if len(crossed) != 1: continue
                        sd2, q2 = crossed[0]
                        a2, b2, lo2, hi2 = self._dim_extent(q2, q2.get("text_at", "max"))
                        txt2 = (q2.get("txt") or (num(abs(q2["L"] - q2["base"])) if "L" in q2 else "")) + "*"
                        tw2 = _ProbeSheet().twidth(txt2, 3.5) / kp
                        if (b2 - a2) * kp < tw2 * kp + 2: continue
                        inner = 3.5 / kp if (lo2, hi2) == (a2, b2) else 0.5 / kp
                        s2, g2_old = (q2["off"], q2.get("text_at", "max"), q2.get("text_c")), geo[id(q2)]
                        for x in (a, b):
                            for c_ in (x - tw2 / 2 - 1.3 / kp, x + tw2 / 2 + 1.3 / kp):
                                if not (a2 + inner + tw2 / 2 <= c_ <= b2 - inner - tw2 / 2): continue
                                q2["text_c"] = c_
                                geo[id(q)], geo[id(q2)] = g1, self._dim_geom(q2)
                                if not score(q, sd, g1) and not score(q2, sd2, geo[id(q2)]):
                                    done = True; break
                            if done: break
                        if done: break
                        q2["off"], q2["text_at"], q2["text_c"] = s2; geo[id(q2)] = g2_old
                    if done: break
                if done:
                    if vn in self.margins: self.margins[vn][sd] = max(self.margins[vn][sd], q["off"] + 7)
                else:
                    q["off"], q["text_at"], q["text_c"] = s1; geo[id(q)] = self._dim_geom(q)

    def _text_at(self, q, vn, horizontal):
        return q.get("text_at", "max")

    def _text_c(self, q, vn, horizontal, orgs, k):
        c = q.get("text_c")
        if c is None or vn not in orgs: return None
        return orgs[vn][0 if horizontal else 1] + c * k

    def _dim_extent(self, q, text_at="max"):
        if "pl" in q:
            p1, p2 = q["pl"], q["pb"]; al = 0 if q.get("axis") == 0 else 1
        else:
            p1, p2 = q["p1"], q["p2"]; al = 0 if q["h"] else 1
        a, b = sorted((p1[al], p2[al]))
        kp = self.cfg.get("min_scale") or 1.0
        txt = (q.get("txt") or (num(abs(q["L"] - q["base"])) if "L" in q else "")) + "*"
        tw = _ProbeSheet().twidth(txt, 3.5); AL = 3.5
        L = (b - a) * kp
        if L >= tw + 2 * AL + 2: lo, hi = a, b
        elif L >= tw + 2: lo, hi = a - (AL + 2) / kp, b + (AL + 2) / kp
        elif text_at == "min": lo, hi = a - (AL + 1.5 + tw) / kp, b + (AL + 2) / kp
        else: lo, hi = a - (AL + 2) / kp, b + (AL + 1.5 + tw) / kp
        return a, b, lo, hi

    def _pack_levels(self, lst, start):
        kp = self.cfg.get("min_scale") or 1.0
        gap = 1.0 / kp
        placed = []
        zones = getattr(self, "_cut_zones", {}).get((lst[0]["view"], lst[0]["side"]), []) if lst else []

        def lmin(lo_, hi_):
            need = [depth for z0, z1, depth in zones if lo_ < z1 + gap and z0 < hi_ + gap]
            if not need: return 0
            return max(0, int(math.ceil((max(need) + self.CUT_DIM_CLEAR - start) / 8.0 - 1e-9)))

        def conflict(e1, L1, e2, L2):
            if L1 == L2:
                touch = e1["in"] and e2["in"] and (abs(e1["a"] - e2["b"]) < 1e-6 or abs(e1["b"] - e2["a"]) < 1e-6)
                return 2 if ((not touch) and e1["lo"] < e2["hi"] + gap and e2["lo"] < e1["hi"] + gap) else 0
            lo_e, hi_e = (e1, e2) if L1 < L2 else (e2, e1)
            sev = 0
            for x in (hi_e["a"], hi_e["b"]):
                if abs(x - lo_e["a"]) < 1e-6 or abs(x - lo_e["b"]) < 1e-6: continue
                if lo_e["num"][0] - gap < x < lo_e["num"][1] + gap: return 2
                if lo_e["a"] + 1e-6 < x < lo_e["b"] - 1e-6: sev = 1
                if any(r0 + 1e-6 < x < r1 - 1e-6 for r0, r1 in lo_e["arr"]): sev = 1
            return sev

        def blockers(e, L):
            return [o for o in placed if conflict(e, L, o, o["L"])]

        AL = 3.5 / kp

        def entry(q, ta):
            a_, b_, lo_, hi_ = self._dim_extent(q, ta)
            e = {"a": a_, "b": b_, "lo": lo_, "hi": hi_, "in": (lo_, hi_) == (a_, b_), "q": q, "ta": ta}

            txt = (q.get("txt") or (num(abs(q["L"] - q["base"])) if "L" in q else "")) + "*"
            tw = _ProbeSheet().twidth(txt, 3.5) / kp
            if e["in"] or (b_ - a_) >= tw + 2.0 / kp: e["num"] = ((a_ + b_) / 2 - tw / 2, (a_ + b_) / 2 + tw / 2)

            elif ta == "min": e["num"] = (min(lo_, a_ - AL - 1.0 / kp - tw), a_ - AL)
            else: e["num"] = (b_ + AL, max(hi_, b_ + AL + 1.0 / kp + tw))
            e["arr"] = [] if e["in"] else [(a_ - AL, a_), (b_, b_ + AL)]
            e["lmin"] = lmin(min(lo_, e["num"][0]), max(hi_, e["num"][1]))
            return e

        def place(e):
            nmax = max([o["L"] for o in placed] + [-1]) + 1
            first_free = soft = None
            lm = e.get("lmin", 0)
            for L in range(lm, max(nmax, lm) + 1):
                sev = max([conflict(e, L, o, o["L"]) for o in placed] + [0])
                if sev == 0: return L, True
                if sev == 1 and soft is None: soft = L
                if first_free is None and not any(o["L"] == L and conflict(e, L, o, L) for o in placed): first_free = L
            return (soft if soft is not None else (first_free if first_free is not None else nmax)), False
        for q in lst:
            vg = getattr(self, "VG", {}).get(q["view"])
            al_ = (0 if q.get("axis") == 0 else 1) if "pl" in q else (0 if q.get("h") else 1)
            best = None
            for ta in ("max", "min"):
                e = entry(q, ta)
                L, clean = place(e)
                if not clean:
                    for o in blockers(e, L if L is not None else 0):
                        if o["in"]: continue
                        f = entry(o["q"], "min" if o["ta"] == "max" else "max"); f["L"] = o["L"]
                        others = [x for x in placed if x is not o]
                        if any(conflict(f, f["L"], x, x["L"]) for x in others): continue
                        if conflict(e, L, f, f["L"]): continue
                        o.update(f)
                    L, clean = place(e)

                out_ = 0 if (vg is None or e["in"]) else int(e["lo"] < vg.bb[al_] - 1e-6 or e["hi"] > vg.bb[al_ + 2] + 1e-6)
                key = (not clean, out_, L)
                if best is None or key < best[0]: best = (key, e, L)
                if e["in"]: break
            key, e, L = best
            e["L"] = L
            placed.append(e)

        for _ in range(3):
            moved = False
            for o_ in placed:
                if not any(conflict(o_, o_["L"], x, x["L"]) == 2 and x["L"] > o_["L"] for x in placed if x is not o_):
                    continue
                top = max(x["L"] for x in placed) + 1
                others = [x for x in placed if x is not o_]
                for ta in (o_["ta"], "min" if o_["ta"] == "max" else "max"):
                    f = entry(o_["q"], ta)
                    if max([conflict(f, top, x, x["L"]) for x in others] + [0]) < 2:
                        o_.update(f); o_["L"] = top; moved = True; break
            if not moved: break
        used = sorted(set(e["L"] for e in placed))
        remap = {}
        for L in used:
            remap[L] = max([max(remap.values()) + 1 if remap else 0] + [e.get("lmin", 0) for e in placed if e["L"] == L])
        levels = set()
        for e in placed:
            e["L"] = remap[e["L"]]
            e["q"]["off"] = start + 8 * e["L"]; e["q"]["level"] = e["L"]; e["q"]["text_at"] = e["ta"]
            levels.add(e["L"])
        return max(levels) + 1 if levels else 1

    def _auto_sections(self, V, secs):
        if not self.c("auto_sections") or self.c("mode") == "full" or self.free: return []
        C = self.d.get("contours") or {}
        if not C or "error" in C or not C.get("slabs"): return []
        fr = self.d["frames"]; main = fr["main"]; tm = main[2]
        self._plan(V, [], [dict(s_) for s_ in secs], [])
        left = [(el, r_) for el, r_ in self._unplaced if r_["axis"] in (0, 1, 2) and r_.get("vpt") is None]

        hid_lv = sorted(set(KEY(L) for L in getattr(self, "_chain_hidden", [])))
        for L in hid_lv:
            left.append(({"feature": "Z%s" % num(L / 100.0), "z": None},
                         {"axis": 2, "v": L / 100.0, "alt": [], "what": "уровень только на штриховых линиях"}))
        out = []
        if not left: return out
        used = set(s["name"] for s in secs)

        cands = []
        for nm, sd in (self.d.get("sections") or {}).items():
            if nm in used or not isinstance(sd, dict) or not sd.get("hatch"): continue
            n = sd["plane"][1]
            frame = sd.get("frame") or next((f for f in fr.values() if dot(f[2], n) > 1 - 1e-6), None)
            if not frame: continue
            lvs = [vn for vn in ["main"] + [x for x in V if x != "main"] if vn in V and abs(dot(fr[vn][2], n)) < 1e-6]
            if not lvs: continue
            pts = [q for pl in sd.get("vh", []) + sd.get("hatch", []) for q in pl]
            bb = sd.get("bb") or [min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)]
            cands.append((nm, dict(sd, bb=bb), frame, lvs[0]))
        lv = [vn for vn in ("left", "below", "right", "above") if vn in V and abs(dot(fr[vn][2], tm)) < 1e-6]
        if lv:
            for z in sorted(set(round((el["z"][0] + el["z"][1]) / 2, 3) for el, r_ in left if el.get("z") and r_["axis"] in (0, 1))):
                sd = slab_plan_section(C, z, main, "auto")
                if sd: cands.append((None, sd, sd["frame"], lv[0]))

        if hid_lv or any(r_["axis"] == 2 for el, r_ in left):
            for sd in self._cut_candidates([r_["v"] for el, r_ in left if r_["axis"] == 2]):
                cands.append((None, sd, sd["frame"], "main"))

        def covers(sd, frame):
            g = _VG({"bb": sd["bb"], "vh": list(sd.get("vh", [])) + [list(pl) + [pl[0]] for pl in sd["hatch"]]})
            amap = _ax_map(frame, main); is_plan = abs(abs(dot(frame[2], tm)) - 1) < 1e-6
            hit = []
            for el, r_ in left:
                ok = False
                for av in (0, 1):
                    if amap[av] is None or amap[av][0] != r_["axis"]: continue
                    sg = amap[av][1]
                    for v, p_ in [(r_["v"], None)] + list(r_["alt"]):
                        if p_ is not None and is_plan: ok = self._on_vis(g, (p_[0], p_[1]))
                        elif not r_["what"].startswith("центр"): ok = bool(self._vis_line(g, av, sg * v))
                        if ok: break
                if ok: hit.append((el, r_))
            return hit
        n_auto = 0

        clutter = lambda sd: (sd.get("pieces") or 1) + 3 * max(0, (sd.get("holes_cut") or 0) - (sd.get("axes_in") or 0))
        for n_ in range(int(self.c("auto_sections_max"))):
            best = None
            for c_ in cands:
                hit = covers(c_[1], c_[2])
                if hit and (best is None or len(hit) > len(best[1]) or (len(hit) == len(best[1]) and clutter(c_[1]) < clutter(best[0][1]))):
                    best = (c_, hit)
            if not best: break
            (nm, sd, frame, lvn), hit = best
            cands.remove(best[0])
            if nm is None:
                n_auto += 1; nm = "auto%d" % n_auto
                while nm in used: nm += "'"
                sd = dict(sd, name=nm)
            used.add(nm)
            out.append({"key": "sec:" + nm, "name": nm, "data": sd, "frame": frame, "bb": sd["bb"], "slot": "extra",
                        "line_view": lvn, "letter": None, "auto": True, "export": sd.get("auto") not in ("plan", "cut"),
                        "covers": sorted(set(el["feature"] for el, r_ in hit))})
            left = [x for x in left if x not in hit]
            if not left: break
        return out

    def _cut_candidates(self, levels):
        C = self.d.get("contours") or {}
        fr = self.d["frames"]; R, U, T = fr["main"]
        keys = set(KEY(L) for L in levels)
        if not keys or not C.get("slabs"): return []
        fy = fr.get("below") if "below" in fr and abs(abs(dot(fr["below"][2], U)) - 1) < 1e-6 else [list(R), [-x for x in T], list(U)]
        fx = fr.get("left") if "left" in fr and abs(abs(dot(fr["left"][2], R)) - 1) < 1e-6 else [list(T), list(U), [-x for x in R]]
        holes = self.d.get("holes") or []
        bad = [u_ for u_ in C.get("unsupported") or [] if u_.get("kind") in ("non_prismatic", "surface") and u_.get("bb_main")]
        walls = ([], [])
        for f in C.get("features", []):
            for s_ in f["segs"]:
                if s_["type"] == "line" and _const_axis(s_) is not None: walls[_const_axis(s_)].append(s_["p"][0][_const_axis(s_)])
        out, seen = [], set()
        for f in C.get("features", []):
            if KEY(f["z0"]) not in keys and KEY(f["z1"]) not in keys: continue
            x0, y0, x1, y1 = f["bb"]
            for ax, frame in ((1, fy), (0, fx)):
                v = ((y0 + y1) / 2) if ax == 1 else ((x0 + x1) / 2)
                for _ in range(4):
                    moved = False
                    w_ = [w for w in walls[ax] if abs(w - v) < 0.5]
                    if w_: v = max(w_) + 0.5 if v >= max(w_) else min(w_) - 0.5; moved = True
                    for h in holes:
                        if abs(abs(dot(h["a"], T)) - 1) > 1e-6: continue
                        c_ = (dot(h["foot"], R), dot(h["foot"], U))[ax]
                        rr = max([s_.get("d", 0) for s_ in h["segs"]] + [dd for s_ in h["segs"] for tt, dd in s_.get("ends", [])]) / 2
                        if 1e-3 < abs(c_ - v) < rr + 0.3:
                            v = c_ if abs(c_ - v) < rr / 2 else (c_ + (rr + 0.5) * (1 if v > c_ else -1)); moved = True
                    if not moved: break
                if any(a_ == ax and abs(w_ - v) < 5.0 for a_, w_ in seen): continue
                seen.add((ax, v))
                if any((u_["bb_main"][ax] - 0.01 <= v <= u_["bb_main"][ax + 2] + 0.01) for u_ in bad): continue
                if any(abs(dot(h["a"], T)) < 1 - 1e-6 for h in holes
                       if abs(dot(h["foot"], (R, U)[ax]) - v) < 2 * max([s_.get("d", 0) for s_ in h["segs"]] + [0.1])):
                    continue
                t_ = frame[2]
                off = v * dot(t_, (R, U)[ax])
                sd = slab_cut_section(C, holes, fr["main"], frame, off, "cut")
                if sd: out.append(sd)
                if len(out) >= 10: return out
        return out

    def _completeness(self, sheets, tt, tt_radii, radii_drawn, counts_drawn=frozenset()):
        bases = self._bases3()
        uf = [_UF(), _UF(), _UF()]
        for sh in (sheets if isinstance(sheets, (list, tuple)) else [sheets]):
            for d_ in sh.anno()["dims"] + sh.anno().get("ordinates", []):
                if d_.get("def"): uf[d_["def"][0]].link(d_["def"][1], d_["def"][2])
        for ax_w, a_w, b_w in self._sheet_walls(): uf[ax_w].link(a_w, b_w)

        for ax_ in (0, 1, 2):
            _implied_close(uf[ax_], getattr(self, "_implied", [[], [], []])[ax_], ok=lambda L: L["rep"] in counts_drawn)
        isdef = lambda ax, v: bases[ax] is not None and uf[ax].same(v, bases[ax])
        full = self.report.get("full_model") if self.c("mode") == "full" else None
        emd_ref = any("электронн" in str(t_) and "модел" in str(t_) for t_ in (tt or []))
        bend_r = self._bend_radii(tt)
        worst_of = {}
        elems = self._elements()

        tab_feats, tab_vals = self._table_values(full)
        rank = {None: 0, "emd": 1, "table": 2, "dim": 3}
        out, errs = [], []
        for el in elems:
            items, worst = [], "dim"
            for r_ in el["reqs"]:
                ax = r_["axis"]
                if ax in (0, 1, 2):
                    by = "dim" if any(isdef(ax, v) for v, p in [(r_["v"], None)] + list(r_["alt"])) else None
                    if by is None and (el["feature"] in tab_feats or KEY(r_["v"]) in tab_vals[ax]): by = "table"
                    lab = "%s=%s" % (AXIS_NAME[ax], num(r_["v"]))
                elif ax == "r":
                    ck = tuple(KEY(x) for x in r_["v"])
                    if r_.get("arc"):
                        by = "dim" if ("arc", id(r_["arc"])) in radii_drawn else None
                    else:
                        noted = KEY(r_["v"][2]) in tt_radii and _rounds_corner(el.get("segs") or [], r_.get("seg") or {"type": None})
                        by = "dim" if (noted or ck in radii_drawn) else ("table" if el["feature"] in tab_feats else None)
                    lab = r_["what"]
                elif ax == "wall":
                    by = None; lab = r_["what"]
                elif ax == "chamfer":
                    by = "dim" if r_["v"] in getattr(self, "_chamfers_drawn", set()) else None
                    if by is None and full and self._chamfer_in_contours(r_["v"]): by = "table"
                    lab = r_["what"]
                elif ax == "fillet":
                    by = ("table" if full else "dim") if KEY(r_["v"]) in tt_radii else "emd"
                    if KEY(r_["v"]) in bend_r: by = "dim"

                    elif by == "emd" and full and r_.get("blend") is not None and (
                            self._chamfer_in_contours(r_["blend"]) or self._blend_explained(r_["blend"])):
                        by = "table"
                    lab = r_["what"]
                elif ax == "in_table":
                    by = "table" if full else "emd"; lab = r_["what"]
                elif ax == "emd":
                    by = "dim" if (r_.get("bend_r") is not None and KEY(r_["bend_r"]) in bend_r) else "emd"

                    if by == "emd" and full and el["feature"].startswith("B") and isinstance(r_.get("v"), int)                             and self._blend_explained(r_["v"]):
                        by = "table"
                    lab = r_["what"]
                else:
                    by = "dim"; lab = r_["what"]
                items.append({"req": lab, "what": r_["what"], "by": by})
                if rank[by] < rank[worst]: worst = by
            if el.get("same_as"):
                rw = worst_of.get(el["same_as"])
                by_c = (rw if rw != "dim" else "dim") if el["same_as"] in counts_drawn else None
                for r_ in el.get("waived", []):
                    lab = ("%s=%s" % (AXIS_NAME[r_["axis"]], num(r_["v"]))) if r_["axis"] in (0, 1, 2) else r_["what"]
                    items.append({"req": lab, "what": r_.get("why") or "одинаковый с %s (ГОСТ 2.307 п. 5.45)" % el["same_as"], "by": by_c})
                    if rank[by_c] < rank[worst]: worst = by_c
            worst_of[el["feature"]] = worst
            rec = {"feature": el["feature"], "kind": el["kind"], "defined_by": worst, "items": items}
            for k_ in ("open", "z", "what"):
                if el.get(k_) is not None: rec[k_] = el[k_]
            out.append(rec)
            if worst == "emd" and full and not emd_ref:
                errs.append("полнота: элемент %s (%s) задан только моделью, а ссылки на ЭМД в ТТ варианта full нет: %s "
                            "(ГОСТ Р 2.109 п. 5.4)" % (el["feature"], el["kind"], ", ".join(
                                it["req"] for it in items if it["by"] == "emd")[:200]))
            if worst is None:
                miss = [it["req"] for it in items if it["by"] is None]
                errs.append("полнота: элемент %s (%s%s) не определён на чертеже: %s — нет изображения, где эти кромки "
                            "видны контуром, или размер не поставлен (ГОСТ Р 2.109 пп. 5.4, "
                            "5.5; ГОСТ 2.307 п. 4.2)" % (el["feature"], el["kind"], (", " + el["open"]) if el.get("open") else "",
                                                       ", ".join(miss[:8]) + (" …" if len(miss) > 8 else "")))
        self.report["completeness"] = out
        return errs

    def _contour_segments(self, Vd, orgs, k, secs):
        segs = []
        for vn, v in Vd.items():
            if vn not in orgs: continue
            o = orgs[vn]
            for key in ("vh", "vo"):
                for pl in v.get(key, []):
                    segs += [((o[0] + pl[i][0] * k, o[1] + pl[i][1] * k), (o[0] + pl[i + 1][0] * k, o[1] + pl[i + 1][1] * k))
                             for i in range(len(pl) - 1)]
        for s in secs:
            if s["key"] not in orgs: continue
            o = orgs[s["key"]]; sd = s["data"]
            for pl in list(sd.get("vh", [])) + [list(p_) + [p_[0]] for p_ in sd.get("hatch", [])]:
                segs += [((o[0] + pl[i][0] * k, o[1] + pl[i][1] * k), (o[0] + pl[i + 1][0] * k, o[1] + pl[i + 1][1] * k))
                         for i in range(len(pl) - 1)]
        return segs

    def _image_segments(self, Vd, orgs, k, secs):
        segs = []
        for vn, v in Vd.items():
            if vn not in orgs: continue
            o = orgs[vn]
            keys = ["vh", "vo", "vs"] + (["hh", "ho"] if self.hidden(vn) else [])
            for key in keys:
                for pl in v.get(key, []):
                    for i in range(len(pl) - 1):
                        segs.append(((o[0] + pl[i][0] * k, o[1] + pl[i][1] * k), (o[0] + pl[i + 1][0] * k, o[1] + pl[i + 1][1] * k)))
        for s in secs:
            if s["key"] not in orgs: continue
            o = orgs[s["key"]]; sd = s["data"]
            for pl in list(sd.get("vh", [])) + [list(p_) + [p_[0]] for p_ in sd.get("hatch", [])]:
                for i in range(len(pl) - 1):
                    segs.append(((o[0] + pl[i][0] * k, o[1] + pl[i][1] * k), (o[0] + pl[i + 1][0] * k, o[1] + pl[i + 1][1] * k)))
        for X, Y, R in getattr(self, "_hole_circles", []):
            n = 24
            pts = [(X + R * math.cos(2 * math.pi * i / n), Y + R * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]
            segs += list(zip(pts[:-1], pts[1:]))
        segs += list(getattr(self, "_centre_lines", []))
        return segs

    def _cut_line_findings(self, sh, D, name):
        an = sh.anno()
        letters = [b for kind, b in an["boxes"] if kind == "section_letter"]
        lines = []
        for d_ in D:
            ext = [tuple(map(tuple, s_)) for s_ in d_.get("ext", [])]
            lines.append((d_, [tuple(map(tuple, s_)) for s_ in d_.get("segs", []) if tuple(map(tuple, s_)) not in ext], ext))
        near = lambda seg, segs_: any(_lc.seg_seg_dist(seg[0], seg[1], p_, q_) < self.CUT_LINE_GAP for p_, q_ in segs_)
        out = []
        for ce in an.get("cut_ends", []):
            (tx, ty), (qx, qy) = ce["tip"], ce["tail"]
            L = math.hypot(tx - qx, ty - qy) or 1.0
            ux, uy = (tx - qx) / L, (ty - qy) / L
            hb = (tx - ux * ce["head"], ty - uy * ce["head"])
            stroke, head, shaft = tuple(map(tuple, ce["stroke"])), (hb, (tx, ty)), ((qx, qy), hb)
            for d_, dl, ext in lines:
                if near(stroke, dl + ext) or near(head, dl + ext):
                    out.append("штрих или наконечник стрелки линии сечения на линии размера %s или ближе %s мм к ней "
                               "(ГОСТ 2.305 п. 6.5, ГОСТ 2.303 табл. 2)" % (name(d_), num(self.CUT_LINE_GAP)))
                elif near(shaft, dl):
                    out.append("стрелка линии сечения на размерной линии размера %s или ближе %s мм к ней "
                               "(ГОСТ 2.307 п. 5.12, ГОСТ 2.303 табл. 2)" % (name(d_), num(self.CUT_LINE_GAP)))
        for d_, dl, ext in lines:
            for lb in letters:
                if boxes_overlap(lb, d_["box"]) or any(seg_hits_box(p_, q_, lb) for p_, q_ in dl + ext):
                    out.append("буква линии сечения на размере %s (ГОСТ 2.307 п. 5.31, ГОСТ Р 2.316 п. 5.1)" % name(d_))
                    break
        for cl in an.get("cut_letters", []):
            dist = min([box_seg_dist(cl["box"], p_, q_) for p_, q_ in cl["own"]] or [0.0])
            if dist > cl["size"] + 1e-6:
                out.append("буква «%s» линии сечения в %s мм от своей стрелки (больше размера шрифта %s мм; ГОСТ 2.305 "
                           "п. 6.6: буквы — около стрелок)" % (cl["txt"], num(dist, 1), num(cl["size"])))
        return out

    def _readability(self, sh, Vd, orgs, k, boxes, secs):
        D = sh.anno()["dims"] + sh.anno().get("ordinates", [])
        grid = SegGrid(self._image_segments(Vd, orgs, k, secs) + [tuple(map(tuple, s_)) for s_ in sh.anno().get("cut_segs", [])],
                       cell=4.0)
        other_boxes = [(kind, b) for kind, b in sh.anno()["boxes"] if kind not in ("roughness", "radius")]
        found = []
        name = lambda d_: "«%s» (%s)" % (d_["text"], VIEW_NAME.get(d_.get("view"), d_.get("view")))
        for i, d_ in enumerate(D):
            b = d_["box"]
            eb = (b[0] - NUM_CLEAR, b[1] - NUM_CLEAR, b[2] + NUM_CLEAR, b[3] + NUM_CLEAR)
            sb = (b[0] + 0.15, b[1] + 0.15, b[2] - 0.15, b[3] - 0.15)
            n = grid.hits(eb)
            if n: found.append("число %s ближе %s мм к линии изображения (%d линий; ГОСТ 2.307 п. 5.31)" % (name(d_), num(NUM_CLEAR), n))
            if any(seg_hits_box(p, q, sb) for p, q in d_.get("ext", [])):
                found.append("число %s пересечено своей выносной линией (ГОСТ 2.307 п. 5.31)" % name(d_))
            for j, e in enumerate(D):
                if j == i: continue
                if j > i and boxes_overlap(eb, e["box"]):
                    found.append("числа %s и %s ближе %s мм друг к другу" % (name(d_), name(e), num(NUM_CLEAR)))
                if any(seg_hits_box(p, q, sb) for p, q in e["segs"]):
                    found.append("число %s пересечено линией размера %s (ГОСТ 2.307 п. 5.31)" % (name(d_), name(e)))
                    continue
            for kind, ob in other_boxes:
                if boxes_overlap(eb, ob):
                    found.append("число %s ближе %s мм к надписи «%s» (ГОСТ 2.307 п. 5.31, ГОСТ Р 2.316 п. 5.1)" % (name(d_), num(NUM_CLEAR), kind))
        for rr in getattr(self, "_radius_recs", []):
            b = rr["box"]; eb = (b[0] - NUM_CLEAR, b[1] - NUM_CLEAR, b[2] + NUM_CLEAR, b[3] + NUM_CLEAR)
            n = grid.hits(eb)
            if n: found.append("число «%s» (%s) ближе %s мм к линии изображения (%d линий; ГОСТ 2.307 п. 5.31)" % (rr["text"], VIEW_NAME.get(rr["view"], rr["view"]), num(NUM_CLEAR), n))
            for d_ in D:
                db = d_["box"]
                if (boxes_overlap(eb, db) or any(seg_hits_box(p_, q_, b) for p_, q_ in d_["segs"])

                        or any(seg_hits_box(p_, q_, (db[0] - NUM_CLEAR, db[1] - NUM_CLEAR, db[2] + NUM_CLEAR, db[3] + NUM_CLEAR))
                               for p_, q_ in rr["segs"])):
                    found.append("число «%s» и размер %s мешают друг другу (ГОСТ 2.307 п. 5.31)" % (rr["text"], name(d_)))
            for r2 in getattr(self, "_radius_recs", []):
                if r2 is rr: continue
                if boxes_overlap(eb, r2["box"]) or any(seg_hits_box(p_, q_, b) for p_, q_ in r2["segs"]):
                    found.append("числа радиусов «%s» и «%s» мешают друг другу (ГОСТ 2.307 п. 5.31)" % (rr["text"], r2["text"]))
        found += self._cut_line_findings(sh, D, name)

        cm_ = sh.anno().get("centre_marks") or []
        if cm_:
            lines_ = list(grid.segs) + [tuple(map(tuple, s_)) for d_ in D for s_ in d_["segs"]]
            cont_ = self._contour_segments(Vd, orgs, k, secs)
            for m_ in cm_:
                C_ = m_["c"]
                for d, E_ in m_["ends"]:
                    e_ = math.hypot(E_[0] - C_[0], E_[1] - C_[1])
                    for kind_, dist_ in mark_stroke_findings(C_, d, e_, lines_, cont_):
                        found.append("знак центра (%s; %s): %s в %s мм от линии (< %s, ГОСТ 2.303 п. 6, табл. 2)" % (
                            num(C_[0], 1), num(C_[1], 1), "конец штриха" if kind_ == "end" else "штрих идёт вдоль линии",
                            num(dist_, 2), num(MARK_CLEAR, 1)))

        AL = 3.5
        arrows = []
        for i, d_ in enumerate(D):
            if d_.get("ordinate"):
                for P_, E_ in d_.get("ext", []):
                    if d_["text"] == "0": continue
                    t_ = P_[0] if d_["horizontal"] else P_[1]
                    sgn_ = 1 if t_ > d_.get("ord_base", t_) else -1
                    arrows.append((i, d_["horizontal"], d_["pos"], t_, sgn_))
                continue
            if d_.get("mode") == "inside":
                arrows += [(i, d_["horizontal"], d_["pos"], d_["a"], -1), (i, d_["horizontal"], d_["pos"], d_["b"], 1)]
            else:
                arrows += [(i, d_["horizontal"], d_["pos"], d_["a"], 1), (i, d_["horizontal"], d_["pos"], d_["b"], -1)]
        bad_ar = set()
        for x_ in range(len(arrows)):
            i1, h1, p1, t1, s1 = arrows[x_]
            for y_ in range(x_ + 1, len(arrows)):
                i2, h2, p2, t2, s2 = arrows[y_]
                if i1 == i2 or h1 != h2 or abs(p1 - p2) > 0.3: continue
                if abs(t1 - t2) < 0.05 and s1 != s2:
                    if (t1 - s1 * AL - t1) * (t2 - s2 * AL - t2) < 0: continue
                b1 = sorted((t1, t1 - s1 * AL)); b2 = sorted((t2, t2 - s2 * AL))
                if b1[0] < b2[1] + 0.5 and b2[0] < b1[1] + 0.5:
                    bad_ar.add((min(i1, i2), max(i1, i2)))
        for i1, i2 in sorted(bad_ar):
            found.append("стрелки размеров %s и %s сливаются на одной линии (ГОСТ 2.307 пп. 5.20–5.22)" % (name(D[i1]), name(D[i2])))

        for i, d_ in enumerate(D):
            if d_.get("ordinate"): continue
            b = d_["box"]; ax_ = 0 if d_["horizontal"] else 1
            c_ = (b[ax_] + b[ax_ + 2]) / 2
            if d_.get("mode") != "outside_text_out" and not (d_["a"] - 0.5 <= c_ <= d_["b"] + 0.5):
                found.append("число %s не между своими выносными линиями (ГОСТ 2.307 п. 5.24)" % name(d_))
            eb = (b[0] - NUM_CLEAR, b[1] - NUM_CLEAR, b[2] + NUM_CLEAR, b[3] + NUM_CLEAR)
            own = [tuple(map(tuple, s_)) for s_ in d_["segs"]]
            for j, e in enumerate(D):
                if j == i: continue
                for p_, q_ in e["segs"]:
                    if not seg_hits_box(p_, q_, eb): continue
                    vert = abs(p_[0] - q_[0]) < 1e-6; hor = abs(p_[1] - q_[1]) < 1e-6
                    on_own = any((vert and abs(p_[0] - o1[0]) < 0.05 and abs(o1[0] - o2[0]) < 1e-6) or
                                 (hor and abs(p_[1] - o1[1]) < 0.05 and abs(o1[1] - o2[1]) < 1e-6) for o1, o2 in own)
                    if not on_own:
                        found.append("число %s ближе %s мм к линии размера %s — принадлежность неоднозначна (ГОСТ 2.307 п. 5.31)"
                                     % (name(d_), num(NUM_CLEAR), name(e)))
                        break

        tot_in, nd, rel_sum, through = 0.0, 0, 0.0, 0
        for vn, vb in boxes.items():
            w_, h_ = vb[2] - vb[0], vb[3] - vb[1]
            tin, n_ = 0.0, 0
            for d_ in D:
                if d_.get("view") != vn or d_.get("text") == "0": continue
                n_ += 1
                for p_, q_ in d_.get("ext", []):
                    x0_, x1_ = sorted((p_[0], q_[0])); y0_, y1_ = sorted((p_[1], q_[1]))
                    L_ = 0.0; full = 1e9
                    if abs(p_[0] - q_[0]) < 1e-6:
                        if vb[0] < p_[0] < vb[2]: L_ = max(0.0, min(y1_, vb[3]) - max(y0_, vb[1])); full = h_
                    elif abs(p_[1] - q_[1]) < 1e-6:
                        if vb[1] < p_[1] < vb[3]: L_ = max(0.0, min(x1_, vb[2]) - max(x0_, vb[0])); full = w_
                    tin += L_
                    if L_ > 0.5 * full: through += 1
            if n_:
                tot_in += tin; nd += n_; rel_sum += tin / ((w_ + h_) / 2)
        rel = rel_sum / nd if nd else 0.0
        self.report.setdefault("dim_metrics", []).append({"ext_inside_mm": round(tot_in, 1), "ext_inside_rel": round(rel, 3),
                                                           "ext_through_half": through, "arrow_conflicts": len(bad_ar),
                                                           "dims": len(D)})
        lim = self.c("ext_inside_max")
        if lim is not None and rel > lim:
            found.append("выносные линии через изображения: в среднем %s размера изображения на размер (> %s), %d выносных "
                         "длиннее половины изображения (длинные выносные через вид не "
                         "тянуть)" % (num(rel, 2), num(lim, 2), through))

        for bs in sh.anno().get("bases", []):
            fr_ = bs["frame"]; eb = (fr_[0] - 0.5, fr_[1] - 0.5, fr_[2] + 0.5, fr_[3] + 0.5)
            if bs["link"] < 4.0:
                found.append("рамка базы %s вплотную к треугольнику — нет соединительной линии (ГОСТ Р 2.308 п. 6.3, рис. 24 а)" % bs["letter"])
            n = grid.hits(eb) + sum(1 for p_, q_ in getattr(self, "_marker_segs", []) if seg_hits_box(p_, q_, eb))
            if n: found.append("рамка базы %s на линиях изображения (%d; ГОСТ Р 2.316 п. 5.1)" % (bs["letter"], n))
            for d_ in D:
                if boxes_overlap(eb, d_["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in d_["segs"]):
                    found.append("рамка базы %s задевает размер %s" % (bs["letter"], name(d_))); break
            for kind, ob in sh.anno()["boxes"]:
                if kind in ("base", "base_tri") or not boxes_overlap(eb, ob): continue
                found.append("рамка базы %s задевает надпись «%s»" % (bs["letter"], kind)); break

        groups = {}
        for d_ in D:
            vb = boxes.get(d_.get("view"))
            if not vb or d_.get("inside"): continue
            if d_["horizontal"]:
                side, dist = ("b", vb[1] - d_["pos"]) if d_["pos"] < vb[1] - 1e-6 else (("t", d_["pos"] - vb[3]) if d_["pos"] > vb[3] + 1e-6 else (None, 0))
            else:
                side, dist = ("l", vb[0] - d_["pos"]) if d_["pos"] < vb[0] - 1e-6 else (("r", d_["pos"] - vb[2]) if d_["pos"] > vb[2] + 1e-6 else (None, 0))
            if side is None: continue
            if dist < 10 - 1e-3:
                found.append("размерная линия %s в %s мм от изображения (< 10, ГОСТ 2.307 п. 5.11)" % (name(d_), num(dist, 1)))
            groups.setdefault((d_["view"], d_["horizontal"], side), []).append((dist, d_))
        for key, lst in groups.items():
            lst.sort(key=lambda q: q[0])
            for a_ in range(len(lst)):
                for b_ in range(a_ + 1, len(lst)):
                    (d1, e1), (d2, e2) = lst[a_], lst[b_]
                    if d2 - d1 >= 7 - 1e-3: break
                    if abs(e1["pos"] - e2["pos"]) < 0.05: continue
                    ov = min(max(e1["a"], e1["b"]), max(e2["a"], e2["b"])) - max(min(e1["a"], e1["b"]), min(e2["a"], e2["b"]))
                    if ov > -2.0:
                        found.append("размерные линии %s и %s в %s мм друг от друга (< 7, ГОСТ 2.307 п. 5.11)" % (name(e1), name(e2), num(d2 - d1, 1)))
        return found

    def _fit(self, V, secs, extra_cands, tab_h, tr_h, gap_tt, formats=None, skip=()):
        return next(self._fits(V, secs, extra_cands, tab_h, tr_h, gap_tt, formats, skip), None)

    def _fits(self, V, secs, extra_cands, tab_h, tr_h, gap_tt, formats=None, skip=()):
        cfg = self.cfg

        skip = {(f_, tuple(s_)) for f_, s_ in cfg.get("_skip_fits") or []} | set(skip)
        for fmt in (formats or self.c("formats")):
            land = fmt != "A4"
            x0, y0, x1, y1 = frame_of(fmt)
            fx0, fy0, fx1, fy1 = field_of((x0, y0, x1, y1))
            bw, bh = block_size()
            col_x = x1 - bw
            tt_bot = y0 + bh + gap_tt
            for sc in SCALES:
                k = sc[0] / sc[1]
                if self.cfg.get("min_scale") and k < cfg["min_scale"] - 1e-9: break
                if k > self.c("max_scale") + 1e-9: continue
                if (fmt, tuple(sc)) in skip: continue
                for extra in extra_cands:
                    org, box, ext = self._layout(k, V, secs, extra)
                    vw, vh = ext[2] - ext[0], ext[3] - ext[1]
                    modes = []
                    if land:
                        modes.append(("column", (fx0, fy0, col_x - 5, fy1), tab_h + (8 if tab_h else 0) + tr_h <= fy1 - tt_bot))
                        modes.append(("tables_left", (fx0, fy0 + tab_h + 3, col_x - 5, fy1),
                                      tr_h <= fy1 - tt_bot and col_x - 5 - fx0 >= bw))
                    top_stack = tt_bot + tr_h + 8 + tab_h
                    modes.append(("stack", (fx0, top_stack, fx1, fy1), True))
                    for mode, area, ok in modes:
                        if ok and vw <= area[2] - area[0] and vh <= area[3] - area[1]:
                            yield (fmt, sc, mode, area, org, box, ext, extra)
                for best in self._pack_fits(k, V, secs, extra_cands[0], (x0, y0, x1, y1), land, tab_h, tr_h, gap_tt):
                    yield (fmt, sc) + best

    def _sheet_obstacles(self, sheet, land, mode, tab_h, tr_h, gap_tt):
        x0, y0, x1, y1 = sheet
        fx0, fy0, fx1, fy1 = field_of(sheet)
        bw, bh = block_size()
        col_x = x1 - bw
        tt_bot = y0 + bh + gap_tt
        tt_top = tt_bot + tr_h
        if mode == "column":
            ok = land and tab_h + (8 if tab_h else 0) + tr_h <= fy1 - tt_bot
            obs = [(col_x - 5, y0, x1, tt_top + 8)]
            if tab_h:
                obs.append((col_x - 5, fy1 - tab_h - 8, x1, y1))
            return ok, obs
        if mode == "tables_left":
            ok = land and tab_h > 0 and tr_h <= fy1 - tt_bot and col_x - 5 - fx0 >= bw
            return ok, [(col_x - 5, y0, x1, tt_top + 8), (x0, y0, x0 + 5 + column_width() + 5, y0 + 3 + tab_h + 3)]
        if mode == "free":
            return land, [(col_x - 5, y0, x1, tt_top + 8)]
        top_stack = tt_top + 8 + tab_h
        return top_stack < fy1, [(col_x - 5, y0, x1, top_stack)]

    def _sheets_of(self, b, tables, tab_h, tr_h, gap_tt, tb):
        from . import eskd_fulldim
        fmt, sc, mode, area, org, box, ext, _x = b
        c_ = dict(self.cfg, tb=tb, sheet1=self._sheet1(fmt, mode, area, org, box, ext, tab_h, tr_h, gap_tt),
                  full=dict(self.cfg.get("full") or {}, table_start=1 + len(tables)))
        ex = eskd_fulldim.extra_sheet_formats(self.d, c_, sc[0] / sc[1])
        return None if ex is None else [fmt] + ex

    @staticmethod
    def sheets_key(formats, k):
        fo = list(FORMATS)
        area = sum(FORMATS[f][0] * FORMATS[f][1] for f in formats)
        return (max(fo.index(f) for f in formats), len(formats), area, -k)

    def _best_sheets(self, best, V, secs, extra_cands, tables, tab_h, tr_h, gap_tt, tb):
        fo = list(self.c("formats"))
        keep = getattr(self, "_table_xy", None)
        f0 = self._sheets_of(best, tables, tab_h, tr_h, gap_tt, tb)
        k0 = best[1][0] / best[1][1]

        cands = [(self.sheets_key(f0, k0), best, keep, f0)] if f0 else []
        for fmt in fo[fo.index(best[0]):]:
            if cands and list(FORMATS).index(fmt) > min(c_[0][0] for c_ in cands):
                break
            for b in self._fits(V, secs, extra_cands, tab_h, tr_h, gap_tt, formats=[fmt]):
                txy = getattr(self, "_table_xy", None)
                fs = self._sheets_of(b, tables, tab_h, tr_h, gap_tt, tb)
                if fs:
                    cands.append((self.sheets_key(fs, b[1][0] / b[1][1]), b, txy, fs))
        if not cands:
            self._table_xy = keep
            return best
        key, b, txy, fs = min(cands, key=lambda c_: c_[0])
        self._table_xy = txy
        if b is not best:
            self.report["notes"].append("вариант full: лист 1 — %s, %s: листы чертежа %s вместо %s (наибольший "
                                        "формат, число листов, площадь)" % (b[0], scale_text(b[1]), ", ".join(fs),
                                                                            ", ".join(f0 or ["—"])))
        return b

    def _sheet1(self, fmt, mode, area, org, box, ext, tab_h, tr_h, gap_tt):
        land = fmt != "A4"
        sheet = frame_of(fmt)
        ox = area[0] + (area[2] - area[0] - (ext[2] - ext[0])) / 2 - ext[0]
        oy = area[1] + (area[3] - area[1] - (ext[3] - ext[1])) / 2 - ext[1]
        m = self.margins
        tmode = mode[len("packed_"):] if mode.startswith("packed_") else mode
        _ok, obs = self._sheet_obstacles(sheet, land, tmode, tab_h, tr_h, gap_tt)
        if tmode == "free":
            obs += [(x_ - 5, y_ - h_ - 5, x_ + column_width() + 5, y_ + 5) for (x_, y_), h_ in zip(self._table_xy, self._tab_hs)]
        imgs = []
        for n_, b in box.items():
            b = (b[0] + ox, b[1] + oy, b[2] + ox, b[3] + oy)
            imgs.append(b)
            mm_ = m.get(n_) or {"l": 2, "r": 2, "t": 2, "b": 2}
            obs.append((b[0] - mm_["l"] - 5, b[1] - mm_["b"] - 5, b[2] + mm_["r"] + 5, b[3] + mm_["t"] + 5))
        return {"area": field_of(sheet), "obstacles": obs,
                "images": _ext_of(imgs)}

    def _pack_fit(self, k, V, secs, extra, sheet, land, tab_h, tr_h, gap_tt):
        return next(self._pack_fits(k, V, secs, extra, sheet, land, tab_h, tr_h, gap_tt), None)

    def _pack_fits(self, k, V, secs, extra, sheet, land, tab_h, tr_h, gap_tt):
        m = self.margins
        G = self.c("gap")
        x0, y0, x1, y1 = sheet
        field = field_of(sheet)
        org0, box0, _e = self._layout(k, V, [], ())
        grow = lambda b, mm_: (b[0] - mm_["l"], b[1] - mm_["b"], b[2] + mm_["r"], b[3] + mm_["t"])
        group = [(vn, box0[vn], grow(box0[vn], m[vn])) for vn in box0]
        items, frames = [], {}
        probe = _ProbeSheet()
        for s in secs:
            bb = s["bb"]
            raw = (bb[0] * k, bb[1] * k, bb[2] * k, bb[3] * k)
            e = list(grow(raw, m[s["key"]]))
            lw = probe.twidth("%s–%s" % (s.get("letter") or "Ж", s.get("letter") or "Ж"), 7) / 2 + 1
            cx = (raw[0] + raw[2]) / 2
            e[0] = min(e[0], cx - lw); e[2] = max(e[2], cx + lw)
            items.append((s["key"], raw, tuple(e)))
        for x in extra:
            bb = x["bb"]
            raw = (bb[0] * k, bb[1] * k, bb[2] * k, bb[3] * k)
            items.append((x["key"], raw, grow(raw, m[x["key"]])))
        need = sum((e[2] - e[0]) * (e[3] - e[1]) for _n, _r, e in group + items)
        if need > (field[2] - field[0]) * (field[3] - field[1]):
            return
        col_x = x1 - block_size()[0]

        modes = ("stack", "tables_left", "column", "free") if tab_h else (("column",) if land else ("stack",))
        for mode in modes:
            ok, obs = self._sheet_obstacles(sheet, land, mode, tab_h, tr_h, gap_tt)
            if not ok:
                continue
            if land:
                tx, ty = (field[0] + col_x - 5) / 2, (field[1] + field[3]) / 2
            else:
                tx, ty = (field[0] + field[2]) / 2, (max(o[3] for o in obs) + field[3]) / 2
            res = pack_images(field, obs, group, items, G, (tx, ty))
            if not res:
                continue
            tabs = None
            if mode == "free":
                tabs = self._free_tables(field, obs, group, items, res)
                if tabs is None:
                    continue
            org, box = {}, {}
            for vn in box0:
                d = res[vn]
                org[vn] = (org0[vn][0] + d[0], org0[vn][1] + d[1]); box[vn] = _shr(box0[vn], *d)
            exps = [_shr(e, *res[n]) for n, _r, e in group]
            for n, r, e in items:
                d = res[n]
                org[n] = d; box[n] = _shr(r, *d); exps.append(_shr(e, *d))
            ext = _ext_of(exps)
            ex_out = [dict(x, slot="free") for x in extra]
            self._table_xy = tabs
            yield ("packed_" + mode, ext, org, box, ext, ex_out)

    def _free_tables(self, field, obs, group, items, res):
        g = OccGrid(field)
        for o in obs:
            g.block(o)
        raws = []
        for n_, r_, e_ in list(group) + list(items):
            d = res[n_]
            g.block(_shr(e_, *d), 5.0)
            raws.append(_shr(r_, *d))
        ix0, iy0, ix1, _iy1 = _ext_of(raws)
        g.block((field[0], field[1], ix0, field[3]))
        g.block((ix0, iy0, ix1, field[3]))
        out = []
        for h_ in getattr(self, "_tab_hs", []):
            M = body_map([(g, (0.0, 0.0, column_width(), h_))])
            if M is None or not M.any():
                return None
            jj, ii = np.nonzero(M)
            hh = _cells((0.0, 0.0, column_width(), h_), g.res)[3]
            k_ = int(np.argmax((jj + hh) * 10000 - ii))
            x, ytop = g.x0 + ii[k_] * g.res, g.y0 + (jj[k_] + hh) * g.res
            out.append((x, ytop))
            g.block((x, ytop - h_, x + column_width(), ytop), 6.0)
        return out

    def _compose(self, V, groups, coord_rows, secs0, extra_secs):
        self.report["warnings"] = list(self._w0); self.report["notes"] = list(self._n0)
        secs = [dict(s) for s in secs0] + [dict(s) for s in extra_secs]
        self._secs = secs
        bases = [dict(b) for b in self.c("bases") or []]

        tr_txt = " ".join((it["text"] if isinstance(it, dict) else str(it)) for it in list(self.c("tr") or []) + list(self.c("tech_char") or []))
        if bases and not ((groups and self.c("pos_tol_mode") != "none") or re.search(r"баз", tr_txt, re.I)):
            self.report["notes"].append("знаки баз не нанесены: на них не ссылается ни один допуск (ГОСТ Р 2.308 пп. 6.1, 6.9)")
            bases = []
        xitems = [{"letter": xs.get("letter"), "views": xs["views"]} for xs in self._x_sheets]
        letters = self._assign_letters(xitems + secs, bases)
        self._view_letters = {vn: xi["letter"] for xi in xitems for vn in xi["views"]}
        plan = self._plan(V, groups, secs, bases)
        if bases:
            self._base_dims = self._count_base_dims(plan)
            bases2 = [dict(b, letter=b_["letter"]) for b, b_ in zip(self.c("bases") or [], bases)]
            plan2 = self._plan(V, groups, secs, bases2)
            if [(x["view"], x["side"]) for x in plan2["bases"]] != [(x["view"], x["side"]) for x in plan["bases"]]:
                plan, bases = plan2, bases2
            else:
                plan = self._plan(V, groups, secs, bases)
        self._base_dims_final = self._count_base_dims(plan)
        extra_cands = self._extra_candidates()

        auto = self._auto_tt(groups, bases, coord_rows)
        items = list(self.c("tr") or [])
        items = self._replace_pos_tol(items, auto)
        auto += self._flat_tt(items)
        rad_tt, tt_radii = self._radius_tt(items)
        auto += rad_tt
        self._tt_radii = tt_radii
        self._radius_jobs(secs)
        st = {"secs": secs, "bases": bases, "letters": letters, "plan": plan, "auto": auto, "items": items, "xitems": xitems,
              "tt_radii": tt_radii, "extra_cands": extra_cands}
        self._tt_state(st, groups, coord_rows, extra_cands)
        return st

    def _tt_state(self, st, groups, coord_rows, extra_cands):
        auto, items = st["auto"], st["items"]

        self.star = "*" if self.c("after_coating") else ""
        if self.star:
            txts = [it["text"] if isinstance(it, dict) else it for it in items]
            if any(re.search(r"после покрыти", s_, re.I) for s_ in txts):
                self.report["notes"].append("after_coating: пункт ТТ о размерах после покрытия дан вызывающим — "
                                            "автоматический не добавлен")
            else:
                auto.append({"text": "*Размеры и шероховатость — после покрытия.", "group": "dims"})
            if any(re.search(r"для справок", s_, re.I) for s_ in txts):
                self.warn("after_coating: на чертеже есть справочные размеры («* Размеры для справок», ГОСТ 2.307 "
                          "п. 4.3) — знак «*» означал бы и справочный размер, и размер после покрытия (ГОСТ Р 2.109 "
                          "п. 5.13); разведите знаки (например, «**» для одного из них) или уберите справочные размеры")
        ordered = tt_order(items, auto, self.c("tt_infer"), rank_dims=True)
        self.report["tt_order"] = [(g_, s_[:60]) for g_, s_, src in ordered]
        tt = [s_ for g_, s_, src in ordered]
        tc = list(self.c("tech_char") or [])
        has_thr = any(g["txt"].startswith("M") for g in groups)
        for s_ in tt:
            if has_thr and re.search(r"под резьбу указаны диаметром сверла", s_, re.I):
                self.warn("ТТ противоречит таблице отверстий: «%s…», а в таблице резьба (M…-6H); "
                          "либо cfg['threads'] = False, либо исправить пункт ТТ" % s_[:60])

        probe = _ProbeSheet()
        tables = self._tables(groups, coord_rows)
        self._tab_hs = [-draw_table(probe, 0, 0, i + 1, *t[1:], draw=False, wrap=True) for i, t in enumerate(tables)]
        tab_h = sum(h_ + 6 for h_ in self._tab_hs)
        tt_full = []
        if self.c("mode") == "full":
            try:
                from . import eskd_fulldim
                tt_full = eskd_fulldim.tt_needed(self.d, dict(self.cfg, full=dict(self.cfg.get("full") or {},
                                                                                  table_start=1 + len(tables))))
            except Exception:
                tt_full = []
        tr_h = tt_height(probe, list(tt) + list(tt_full), tc)
        gap_tt = self.c("tt_gap")
        best = self._fit(self.views(), st["secs"], extra_cands, tab_h, tr_h, gap_tt)
        st.update({"auto": auto, "ordered": ordered, "tt": tt, "tc": tc, "tables": tables, "tab_h": tab_h, "tr_h": tr_h,
                   "gap_tt": gap_tt, "best": best, "k": (best[1][0] / best[1][1]) if best else None})

    def _setup_extra_sheets(self):
        specs = self.cfg.get("extra_sheets") or []
        self._x_sheets = []
        if not specs: return
        if self.free or self.c("mode") == "full":
            self.report["notes"].append("extra_sheets: не применяются (%s)" % ("заготовка в свободном состоянии" if self.free
                                         else "вариант full: дальнюю сторону определяют таблицы eskd_fulldim"))
            return
        fr = self.d["frames"]; r, u, t = fr["main"]
        for i, sp in enumerate(specs):
            vs = []
            for vn in sp.get("views", []):
                if vn not in self.d["views"]:
                    if vn != "rear":
                        self.warn("extra_sheets: вида «%s» нет в экспорте — не построен" % vn); continue
                    v = slab_rear_view(self.d.get("contours") or {}, -1)
                    if not v:
                        self.warn("extra_sheets: вид сзади не построен — в экспорте нет contours.slabs"); continue
                    self.d = dict(self.d); self.d["views"] = dict(self.d["views"], rear=v)
                    self.d["frames"] = dict(fr, rear=[[-x for x in r], list(u), [-x for x in t]])
                    fr = self.d["frames"]
                vs.append(vn)
            if vs:
                self._x_sheets.append({"no": len(self._x_sheets) + 2, "views": vs, "format": sp.get("format"),
                                       "scale": sp.get("scale"), "letter": sp.get("letter")})

    def _view_content(self, vn, st, groups):
        plan = st["plan"]
        if any(q.get("view") == vn for q in list(plan.get("dims", [])) + list(plan.get("chain", [])) + list(plan.get("fdims", []))):
            return True
        if any(b.get("view") == vn for b in list(plan.get("bases", [])) + list(plan.get("marks", []))): return True
        if any(g.get("view") == vn for g in groups): return True
        if any(s_.get("line_view") == vn for s_ in st["secs"]): return True
        if getattr(self, "_arrow", None) and self._arrow.get("view") == vn: return True
        if any(j[1] == vn for j in getattr(self, "_rjobs", [])): return True

        if any(lj.get("view") == vn for lj in getattr(self, "_chamfer_leaders", [])): return True

        s_ = getattr(self, "_sheet_s", None)
        if s_ and vn in self.d.get("frames", {}):
            t_ = self.d["frames"][vn][2]
            if any(abs(abs(dot(f["axis"], t_)) - 1) < 1e-6 for f in sheet_bends(self.d.get("faces") or [], s_)): return True
        return False

    def _auto_back_view(self):
        mode = self.cfg.get("back_view", "auto")
        if not mode or self.free or self.c("mode") == "full": return
        if any("rear" in xs["views"] for xs in getattr(self, "_x_sheets", [])): return
        C = self.d.get("contours") or {}
        if not C.get("slabs") or not any(f.get("open") == "back" for f in C.get("features", [])): return
        V = self.views()
        self._plan(V, [], [dict(s_) for s_ in self._sections()], [])
        back = sorted(set(el["feature"] for el, r_ in self._unplaced if el.get("open") == "back" and r_["axis"] in (0, 1)))
        self.__dict__.pop("_elems", None); self.__dict__.pop("_hck", None)
        if not back: return
        specs = list(self.cfg.get("extra_sheets") or []) + [{"views": ["rear"]}]
        self.cfg = dict(self.cfg, extra_sheets=specs)
        self._setup_extra_sheets()
        self.__dict__.pop("_elems", None)
        self.report["back_view"] = {"added": bool(any("rear" in xs["views"] for xs in self._x_sheets)), "elements": back}
        self.report["notes"].append("вид сзади добавлен на дополнительный лист: элементы обратной стороны %s не видны ни на "
                                    "одном изображении листа 1 (ГОСТ 2.305 пп. 4.9, 5.2)" % ", ".join(back))

    def render(self, doc, tb):
        cfg = self.cfg
        self._geom_errs = []
        self.report["leader_crossings"] = []
        self._dim_tol_used = set()
        mat_ = tb.get("material")
        mat_ = mat_.get("assortment", "") if isinstance(mat_, dict) else str(mat_ or "")
        m_s = SHEET_RX.match(mat_)
        self._sheet_s = float(m_s.group(1).replace(",", ".")) if m_s else None
        self._prepare_flat()
        self._setup_extra_sheets()
        self._auto_back_view()
        V = self.views()
        secs0 = self._sections()
        groups = self.hole_groups()
        self._shelves = self._shelf_mode(groups)
        self._groups_shelf = groups if self._shelves else []
        coord_rows = [] if self._shelves else [(nn, x, y, vn) for g in groups for nn, (x, y, h, rec) in zip(g["nums"], g["pts"])
                                               if g["view"] for vn in [g["view"]]]

        self._w0, self._n0 = list(self.report["warnings"]), list(self.report["notes"])
        autos = self._auto_sections(V, secs0)
        st0 = self._compose(V, groups, coord_rows, secs0, [])
        st, rep_auto = st0, {"proposed": [{"name": a["name"], "z": a["data"].get("z"), "export": a.get("export"),
                                           "covers": a["covers"]} for a in autos],
                             "kept": [], "dropped": []}
        if autos:
            for sl in ("extra", "below", "above"):
                stA = self._compose(V, groups, coord_rows, secs0, [dict(a, slot=sl) for a in autos])
                fo = list(FORMATS)
                if stA["best"] and (st0["k"] is None or (stA["k"] >= st0["k"] - 1e-9
                                                         and fo.index(stA["best"][0]) <= fo.index(st0["best"][0]) + 1)):
                    st = stA; rep_auto["kept"] = [{"name": a["name"], "slot": sl, "letter": s_["letter"], "line_view": a["line_view"],
                                                   "covers": a["covers"]} for a in autos for s_ in stA["secs"] if s_["key"] == a["key"]]
                    rep_auto["format"] = (stA["best"][0], scale_text(stA["best"][1]))
                    if st0["best"]: rep_auto["format_without"] = (st0["best"][0], scale_text(st0["best"][1]))
                    break
            if st is st0:
                rep_auto["dropped"] = [a["name"] for a in autos]
            if st is st0:
                st = self._compose(V, groups, coord_rows, secs0, [])
                fe = sorted(set(f for a in autos for f in a["covers"] if f.startswith("F")))
                self.warn("автоматический разрез %s не помещается без уменьшения масштаба %s и без увеличения формата "
                          "больше чем на одну ступень (форматы %s): не построен — элементы %s (и их грани) остаются не "
                          "определёнными; нужен больший формат (cfg['formats']), второй лист или вариант full"
                          % (", ".join(a["name"] for a in autos), scale_text(st0["best"][1]) if st0["best"] else "?",
                             self.c("formats"), ", ".join(fe) or ", ".join(sorted(set(f for a in autos for f in a["covers"])))[:200]))
        self.report["auto_sections"] = rep_auto

        empty = [vn for vn in V if vn != "main" and not self._view_content(vn, st, groups)] if self.c("drop_empty_views") else []
        if empty and len(V) > 1:
            self.cfg = dict(self.cfg, views=[vn for vn in self.view_names() if vn not in empty])
            for c_ in ("_elems", "_parcs", "_hck"): self.__dict__.pop(c_, None)
            V = self.views()
            kept_auto = [a for a in autos if any(s_["key"] == a["key"] for s_ in st["secs"])]
            st = self._compose(V, groups, coord_rows, secs0, kept_auto)
            self.report["views_dropped"] = [{"view": vn, "why": "на виде нет ни размера, ни базы, ни допуска, ни знака, ни "
                                             "отверстия — всё есть на других изображениях (ГОСТ 2.305 п. 4.9)"} for vn in empty]
            self.report["notes"].append("виды %s не выводятся: всё, что они показывают, есть на других изображениях (ГОСТ 2.305 п. 4.9)"
                                        % ", ".join("«%s»" % VIEW_NAME.get(vn, vn) for vn in empty))
        self._V_out = V
        secs, bases, letters, plan = st["secs"], st["bases"], st["letters"], st["plan"]
        auto, items, ordered, tt, tc, tables = st["auto"], st["items"], st["ordered"], st["tt"], st["tc"], st["tables"]
        tab_h, tr_h, gap_tt, best, extra_cands = st["tab_h"], st["tr_h"], st["gap_tt"], st["best"], st["extra_cands"]
        self._secs = secs
        self.report["notes"] = list(dict.fromkeys(self.report["notes"]))
        if best and self.c("mode") == "full":
            best = self._best_sheets(best, V, secs, extra_cands, tables, tab_h, tr_h, gap_tt, tb)
        if not best:
            fmt = self.c("formats")[-1]; sc = (1, 2)
            self.warn("изображения и текст %s из %s — принят %s, %s" % (NO_FIT, self.c("formats"), fmt, scale_text(sc)))
            k = 0.5; org, box, ext = self._layout(k, V, secs, extra_cands[0])
            fr_ = standard().frame(max(FORMATS[fmt]), min(FORMATS[fmt])); fd_ = field_of(fr_)
            best = (fmt, sc, "column", (fd_[0], fd_[1], fr_[2] - block_size()[0] - 5, fd_[3]), org, box, ext, extra_cands[0])
        fmt, sc, mode, area, org, box, ext, extra = best
        k = sc[0] / sc[1]
        tb = dict(tb); tb["scale"] = scale_text(sc)
        mat_lines = self._material(tb)
        self._mass(tb)

        total = 1 + len(self._x_sheets)
        if self.c("mode") == "full":
            try:
                from . import eskd_fulldim
                total = (cfg.get("full") or {}).get("sheets_total") or 1 + eskd_fulldim.extra_sheets_needed(self.d, dict(cfg, tb=tb, sheet1=self._sheet1(
                    fmt, mode, area, org, box, ext, tab_h, tr_h, gap_tt), full=dict(cfg.get("full") or {},
                    table_start=1 + len(tables))), k)
            except Exception as e:
                self.warn("mode='full': число дополнительных листов не определено (%s) — проверить графу «Листов»" % e)
        sh = doc.new(fmt, fmt != "A4", "drawing", tb, 1, total)
        if mat_lines: sh.material_bar(mat_lines)
        T = sh.thin()
        x0s, y0s = sh.x0, sh.y0
        col_x = sh.x1 - block_size()[0]
        tt_bot = sh.y0 + block_size()[1] + gap_tt

        ox = area[0] + (area[2] - area[0] - (ext[2] - ext[0])) / 2 - ext[0]
        oy = area[1] + (area[3] - area[1] - (ext[3] - ext[1])) / 2 - ext[1]
        orgs = {n_: (o[0] + ox, o[1] + oy) for n_, o in org.items()}
        boxes = {n_: (b[0] + ox, b[1] + oy, b[2] + ox, b[3] + oy) for n_, b in box.items()}
        self.orgs = orgs; self.k = k
        S_ = lambda vn, p: (orgs[vn][0] + p[0] * k, orgs[vn][1] + p[1] * k)
        self._tb = tb
        self.hatch_kind = self._hatch_kind(tb)
        self.boxes = boxes
        Vd = {vn: self._declutter(V[vn], vn, k) for vn in V}
        for vn in V:
            adv = self.report["hidden_lines"][vn].get("advice")
            if adv and adv not in self.report["notes"]: self.report["notes"].append(adv)
        for vn in V:
            self._draw_view(sh, Vd[vn], orgs[vn], k, hidden=self.hidden(vn))
            self._rec_image(sh, vn, orgs[vn], k, "view", boxes.get(vn))
        for s in secs:
            self._draw_section(sh, s, orgs, boxes, k, line=False)
        self._draw_holes(sh, groups, Vd, orgs, k)
        star = self.star
        self._resolve_dim_tol(plan)

        for dm in plan["dims"]:
            vn = dm["view"]
            p1, p2 = S_(vn, dm["p1"]), S_(vn, dm["p2"])
            if dm["h"]:
                yd = orgs[vn][1] + dm["pos"] * k + dm["off"]
                rec = sh.dim_linear(p1, p2, yd - max(p1[1], p2[1]), self._number_text(dm["txt"], star, dm), horizontal=True, view=vn,
                                    text_at=self._text_at(dm, vn, True))
            else:
                xd = orgs[vn][0] + dm["pos"] * k - dm["off"]
                rec = sh.dim_linear(p1, p2, min(p1[0], p2[0]) - xd, self._number_text(dm["txt"], star, dm), horizontal=False, view=vn,
                                    text_at=self._text_at(dm, vn, False))
            rec["def"] = dm.get("def")
        self._draw_ordinates(sh, plan, orgs, k)
        for q in list(plan["chain"]) + list(plan.get("fdims", [])):
            vn = q["view"]
            if vn not in orgs or q.get("ordinate"): continue
            pl, pb = S_(vn, q["pl"]), S_(vn, q["pb"])

            txt = self._number_text(q["txt"] if "txt" in q else self._level_text(q["L"], q["base"], q["other"]),
                                    "" if q.get("ted") else star, q)
            if q.get("inside"):
                om = S_(vn, (q["om"], q["om"]))[1 - q["axis"]]
                if q["axis"] == 1:
                    e = 1e-9 if pb[0] > om + 1e-6 else -1e-9
                    rec = sh.dim_linear(pb, pl, e, txt, horizontal=False, view=vn)
                else:
                    e = 1e-9 if pb[1] < om - 1e-6 else -1e-9
                    rec = sh.dim_linear(pb, pl, e, txt, horizontal=True, view=vn)
                rec["def"] = q.get("def"); rec["inside"] = True
                continue
            if q["axis"] == 1:
                edge = orgs[vn][0] + q["edge"] * k
                xd = edge + q["off"] if q["mx"] else edge - q["off"]
                rec = sh.dim_linear(pb, pl, 0, txt, horizontal=False, view=vn, at=xd, text_at=self._text_at(q, vn, False),
                                    text_c=self._text_c(q, vn, False, orgs, k))
            else:
                edge = orgs[vn][1] + q["edge"] * k
                yd = edge + q["off"] if q["mx"] else edge - q["off"]
                rec = sh.dim_linear(pb, pl, 0, txt, horizontal=True, view=vn, at=yd, text_at=self._text_at(q, vn, True),
                                    text_c=self._text_c(q, vn, True, orgs, k))
            rec["def"] = q.get("def")
            if q.get("chamfer") is not None: rec["chamfer"] = q["chamfer"]
            if q.get("ted"):
                b_ = rec["box"]; mg_ = 1.2
                sh.rect(b_[0] - mg_, b_[1] - mg_, b_[2] - b_[0] + 2 * mg_, b_[3] - b_[1] + 2 * mg_, sh.thin())
                rec["ted_box"] = (b_[0] - mg_, b_[1] - mg_, b_[2] + mg_, b_[3] + mg_); rec["ted"] = True
        for ce in {(c_["view"], c_["a"], c_["b"]): c_ for c_ in getattr(self, "_centre_ext", [])}.values():
            if ce["view"] not in orgs: continue
            A_, B_ = S_(ce["view"], ce["a"]), S_(ce["view"], ce["b"])
            L_ = math.hypot(B_[0] - A_[0], B_[1] - A_[1])
            if L_ < 1e-6: continue
            u_ = ((B_[0] - A_[0]) / L_, (B_[1] - A_[1]) / L_)

            mk_ = (ce["view"], KEY(ce["b"][0]), KEY(ce["b"][1])) in getattr(self, "_centres", set())
            e_ = -3.0 if mk_ else 2.0
            if L_ + e_ > 0.5: sh.line(A_[0], A_[1], B_[0] + u_[0] * e_, B_[1] + u_[1] * e_, sh.thin())
        if getattr(self, "_shelf_args", None):
            self._place_hole_shelves(sh, *self._shelf_args); self._shelf_args = None
        self._tt_radii = st["tt_radii"]; self._radius_jobs(secs)
        radii_drawn = self._draw_radii(sh, Vd, secs, orgs, k)
        counts_drawn = self._draw_counts(sh, Vd, secs, orgs, k)
        nch_ = {}
        for d_ in sh.anno()["dims"]:
            if d_.get("chamfer") is not None: nch_[d_["chamfer"]] = nch_.get(d_["chamfer"], 0) + 1
        self._chamfers_drawn = set(i_ for i_, n_ in nch_.items() if n_ >= getattr(self, "_chamfer_need", {}).get(i_, 1))
        self._chamfers_drawn |= self._draw_chamfer_leaders(sh, Vd, orgs, k)
        for q in self.c("_debug_dims") or []:
            vn = q["view"]
            rec = sh.dim_linear(S_(vn, q["p1"]), S_(vn, q["p2"]), 0, q["txt"], horizontal=q["h"], view=vn,
                                at=(orgs[vn][1 if q["h"] else 0] + q["at"] * k))
            rec["def"] = None

        full = self.c("mode") == "full"
        self._marker_segs = []

        for vn in sorted(plan["coord"], key=lambda v: (list(VIEW_NAME).index(v) if v in VIEW_NAME else len(VIEW_NAME), v)):
            if full and vn == "main": continue
            if vn not in orgs: continue
            o_ = self._view_origin(vn)
            self._coord_marker(sh, vn, V[vn], orgs[vn], k, sx=o_[2], sy=o_[3])

        self._draw_bases(sh, plan, Vd, orgs, k, secs)
        if self._arrow and self._x_sheets:
            self._draw_view_arrow(sh, V, orgs, boxes, k, st["xitems"][0]["letter"], self._x_sheets[0]["no"])

        for s in secs:
            self._draw_cut_line(sh, s, orgs, boxes, k)

        if full:
            try:
                from . import eskd_fulldim
            except ImportError as e:
                self.warn("mode='full': модуль eskd_fulldim не найден (%s) — полное образмеривание не выполнено" % e)
            else:
                fcfg = dict(cfg)
                fcfg["hatch_material"] = self.hatch_kind
                fcfg["view_boxes"] = dict(boxes)

                if "main" in Vd:
                    fcfg["main_lines"] = [pl for key_ in ["vh", "vo", "vs"] + (["hh", "ho"] if self.hidden("main") else [])
                                          for pl in Vd["main"].get(key_, [])]
                fcfg["obstacle_segs"] = list(getattr(self, "_centre_lines", [])) + [
                    seg_ for X_, Y_, R_ in getattr(self, "_hole_circles", []) for seg_ in zip(
                        [(X_ + R_ * math.cos(2 * math.pi * i_ / 24), Y_ + R_ * math.sin(2 * math.pi * i_ / 24)) for i_ in range(24)],
                        [(X_ + R_ * math.cos(2 * math.pi * (i_ + 1) / 24), Y_ + R_ * math.sin(2 * math.pi * (i_ + 1) / 24)) for i_ in range(24)])]
                fl = dict(fcfg.get("full") or {})
                fl.setdefault("used_letters", sorted(set(letters)))
                fl.setdefault("table_start", 1 + len(tables))

                fl.setdefault("bend_radii", sorted(x_ / 100.0 for x_ in self._bend_radii(list(tt) + list(self.report.get("tt") or []))))
                fcfg["full"] = fl
                fcfg.setdefault("tb", tb)
                fcfg["sheet1"] = self._sheet1(fmt, mode, area, org, box, ext, tab_h, tr_h, gap_tt)
                n_tt0 = len(self.report["tt"])

                eskd_fulldim.add_full_definition(sh, self.d, V, orgs, k, fcfg, self.report)
                extra_tt = self.report["tt"][n_tt0:]

                sizes_ = set()
                for ch_ in self.report.get("chamfers") or []:
                    if ch_["blend"] in self._chamfers_drawn:
                        m_ = re.search(r"(\d+(?:,\d+)?)\*?×45°", ch_["text"])
                        if m_: sizes_.add(m_.group(1))
                        elif ch_.get("size"): sizes_.add(ch_["size"])
                keep_ = [x for x in extra_tt if not any(re.match(r"^Фаска %s×45°" % re.escape(z_), x) for z_ in sizes_)]
                if len(keep_) != len(extra_tt):
                    self.report["notes"].append("фаски, проставленные на листе, из ТТ eskd_fulldim убраны: %d" % (len(extra_tt) - len(keep_)))
                    self.report["tt"] = self.report["tt"][:n_tt0] + keep_
                extra_tt = keep_
                if extra_tt:
                    ordered = tt_order(items, auto + extra_tt, self.c("tt_infer"), rank_dims=True)
                    tt = [s_ for g_, s_, src in ordered]
                    self.report["tt_order"] = [(g_, s_[:60]) for g_, s_, src in ordered]

        if self.flat and not self.free and "flat" in orgs:
            self._draw_flat(sh, orgs["flat"], boxes["flat"], k, extra[0]["slot"])
        if self.free:
            self._draw_free(sh, orgs, boxes, k)

        if "iso" in orgs:
            self._draw_view(sh, self.d["views"]["iso"], orgs["iso"], k, hidden=False)
            self.report["iso"] = {"slot": next((e_["slot"] for e_ in extra if e_["key"] == "iso"), None), "box": boxes["iso"]}

        tables_xy = None
        tmode = mode[len("packed_"):] if mode.startswith("packed_") else mode
        if tmode == "free":
            for i, t in enumerate(tables):
                x_, y_ = self._table_xy[i]
                draw_table(sh, x_, y_, i + 1, *t[1:], wrap=True)
        elif tmode == "column":
            y = field_of((sh.x0, sh.y0, sh.x1, sh.y1))[3]
            for i, t in enumerate(tables):
                y = draw_table(sh, col_x + 2, y, i + 1, *t[1:], wrap=True) - 6
            tables_xy = y
        elif tmode == "tables_left":
            y = sh.y0 + 3 + tab_h
            for i, t in enumerate(tables):
                y = draw_table(sh, sh.x0 + 5, y, i + 1, *t[1:], wrap=True) - 6
        else:
            y = tt_bot + tt_height(sh, tt, tc) + 8 + tab_h
            for i, t in enumerate(tables):
                y = draw_table(sh, col_x + 2, y, i + 1, *t[1:], wrap=True) - 6
        top_tt = draw_tt_column(sh, col_x, tt_bot, tt, tc)
        if tables_xy is not None and top_tt > tables_xy + 6:
            self.warn("ТТ заходят на таблицы (%.1f > %.1f)" % (top_tt, tables_xy))
        rf_ = self._ra_form()
        if rf_.get("form") == "supply_corner":
            standard().roughness(sh, txt=None, bracket=True, method="not_processed", star=bool(self.star))
            self._check_ra_supply(groups)
        elif self._ra_normed(tb):
            standard().roughness(sh, txt=self.c("ra"), bracket=self.c("ra_other_signs") or bool(self.c("ra_faces")) or bool(self._auto_sheet_planes()),
                                 method=self.c("ra_method"), star=bool(self.star))
        self._check_hole_labels(sh)
        self._report_unsized_levels()
        self._report_face_scope()

        tt_r = set()
        for s_ in tt:
            for m_ in re.finditer(r"(?:Неуказанные радиусы|Радиусы скруглений)\s+(\d+(?:,\d+)?)\s*мм|Скругление R(\d+(?:,\d+)?)\s", s_):
                tt_r.add(KEY(float((m_.group(1) or m_.group(2)).replace(",", "."))))
        errs_r = self._readability(sh, Vd, orgs, k, boxes, secs)
        for bp in self.report.get("bases_placed", []):
            if bp["dims_here"] == 0 and bp["dims_other"] > 0:
                errs_r.append("база %s (%s) на виде «%s», где от неё нет размеров; размеры от неё — на виде «%s» "
                              "(связь базы с размерами не видна)" % (bp["letter"], bp["face"], VIEW_NAME.get(bp["view"], bp["view"]),
                                                                   VIEW_NAME.get(bp["best_other"], bp["best_other"])))
        sheets = [sh]
        for xs, xit in zip(self._x_sheets, st["xitems"]):
            sh2, rd2, cd2, er2 = self._render_extra_sheet(doc, tb, total, k, fmt, plan, groups, xs, xit["letter"])
            sheets.append(sh2); radii_drawn |= rd2; counts_drawn |= cd2
            errs_r += ["лист %d: %s" % (xs["no"], e_) for e_ in er2]
        errs_r += ["линии-выноски %s и %s на изображении «%s» пересекаются (ГОСТ Р 2.316-2023 п. 5.7)"
                   % (a_, b_, self._img_name(v_) if not str(v_).startswith("sec:") else v_[4:])
                   for a_, b_, v_ in self.report.get("leader_crossings") or []]
        errs_c = self._completeness(sheets, tt, tt_r, radii_drawn, counts_drawn) if not self.free else self._completeness_free(sh)
        self.report["readability"] = errs_r
        self.report["sheets"] = len(sheets)
        self.report["feature_dims"] = [(q["txt"], q["view"], AXIS_NAME[q["def"][0]] if q.get("def") else "фаска")
                                       for q in plan.get("fdims", [])]

        self.report["off_base"] = list(getattr(self, "_off_base", []))
        self.report["steps"] = list(getattr(self, "_steps", []))
        self.report["closed_chains"] = self._closed_chains(plan)

        self.report["identical_links"] = [{"axis": ax_, "a": round(L["a"], 3), "b": round(L["b"], 3), "rep": L["rep"], "copy": L["copy"],
                                           "kind": L["kind"], "conds": [[round(c, 3), round(d, 3)] for c, d in L["conds"]]}
                                          for ax_ in (0, 1, 2) for L in getattr(self, "_implied", [[], [], []])[ax_]]
        errs_c = list(errs_c) + ["замкнутая размерная цепь (ГОСТ 2.307 п. 4.13): размер %s по %s на «%s» — его концы уже связаны "
                                 "другими размерами%s" % (c_["txt"], c_["axis"], VIEW_NAME.get(c_["view"], c_["view"]),
                                                          " и одинаковыми элементами (п. 5.45, 5.48)" if c_["via_identical"] else "")
                                 for c_ in self.report["closed_chains"]]
        errs_c += getattr(self, "_geom_errs", [])
        errs_c += self._dim_tol_errors()
        errs_c += self._unimaged_ext(plan)
        errs_c += ["положение оси отверстия %s не проставлено на изображении (таблиц отверстий нет, ГОСТ 2.307 п. 5.52; "
                   "ГОСТ Р 2.308 п. 7.1)" % el["feature"][1:] for el, r_ in getattr(self, "_unplaced", []) if r_.get("hole")]
        soft_ = []
        if self.c("mode") == "full":
            lo_ = self.report.get("label_overlaps") or 0
            if lo_:
                errs_r.append("вариант full: %d номеров точек контуров перекрываются — номера нечитаемы (ГОСТ Р 2.316 "
                              "п. 5.1: надпись чёткая); нужен выносной элемент или больший масштаб" % lo_)

            from . import eskd_fulldim
            lc_ = self.report.get("label_check") or {}
            shown_ = lambda xs: ", ".join(str(x) if not isinstance(x, (list, tuple)) else "%s/%s" % tuple(x)
                                          for x in xs[:8]) + (" …" if len(xs) > 8 else "")
            if lc_.get("on_lines"):
                errs_r.append("вариант full: номера точек %s на линиях изображения или ближе %s мм к ним (ГОСТ 2.307 "
                              "п. 5.31, ГОСТ Р 2.316 п. 5.1)" % (shown_(lc_["on_lines"]), num(eskd_fulldim.LINE_CLEAR, 2)))
            if lc_.get("crossing"):
                errs_r.append("вариант full: %d пар линий-выносок номеров точек пересекаются (%s; ГОСТ Р 2.316 "
                              "п. 5.7)" % (len(lc_["crossing"]), shown_(lc_["crossing"])))
            if lc_.get("crowded"):
                errs_r.append("вариант full: номера точек %s стоят ближе %s мм друг к другу — читаются как одно "
                              "число (ГОСТ Р 2.316 п. 5.1; ГОСТ 2.303 табл. 2)" % (
                                  shown_(lc_["crowded"]), num(eskd_fulldim.LABEL_GAP, 1)))

            if lc_.get("through"):
                soft_.append(
                    "вариант full: линии-выноски номеров точек пересекают линии изображения или размерные линии (%d "
                    "пересечений; ГОСТ Р 2.316 п. 5.7: не пересекать «по возможности»)" % lc_["through"])

            un_ = (self.d.get("contours") or {}).get("unsupported") or []
            byU = {c_["feature"]: c_["defined_by"] for c_ in self.report.get("completeness") or []}
            def drawn_def(u_):
                for i_, w_ in enumerate(un_):
                    if w_.get("kind") == u_.get("kind") and all(abs(a_ - b_) < 1e-6 for a_, b_ in zip(w_.get("bb_main") or [], u_.get("bb_main") or []))                             and all(abs(a_ - b_) < 1e-6 for a_, b_ in zip(w_.get("z") or [], u_.get("z") or [])):
                        return byU.get("U%d" % (i_ + 1)) in ("dim", "table")
                return False
            for u_ in self.report.get("unsupported") or []:
                if u_.get("tt") is None and not u_.get("covered_by") and drawn_def(u_):
                    u_["covered_by"] = "изображение"
                    u_["text"] += "; задано на изображении (дуга профиля с центром, фаска или радиус гиба)"
                if u_.get("tt") is None and not u_.get("covered_by"):
                    errs_c.append("вариант full: элемент без определения — %s (ни таблицей, ни строкой ТТ; ГОСТ Р 2.109 "
                                  "п. 5.4)" % (u_.get("text") or u_.get("kind")))
            if all(u_.get("tt") is not None or u_.get("covered_by") for u_ in self.report.get("unsupported") or []):
                self.report["notes"] = [n_ for n_ in self.report["notes"] if not n_.startswith("на чертеже остались элементы без однозначного")]
        if soft_:
            self.report["readability_soft"] = soft_
        for o_ in self.report["off_base"]:
            self.warn("размер %s по %s на «%s» — от кромки другого элемента (%s), не от базы: база %s на этом изображении" % (
                num(abs(o_["value"] - o_["anchor"])), o_["axis"], VIEW_NAME.get(o_["view"], o_["view"]), num(o_["anchor"]),
                "есть" if o_["base_on_image"] else "не видна"))

        do_ = self._derived_by_origin(plan)
        if do_:
            self.report["derived_dims"] = [x_["text"] + (self.star or "") for x_ in do_]
            self.report["derived_origin"] = do_
            self.report["notes"].append("размеры до точек пересечения элементов, а не размеры замысла (ГОСТ 2.307 пп. 4.2, 5.16, "
                                        "5.34, 5.44): %s — определяющий размер (радиус, центр дуги, катет фаски) не задан "
                                        "данными изделия; вопрос конструктору" % "; ".join(
                                            "%s (%s: %s)" % (x_["text"], self._img_name(x_["view"]) if not str(x_["view"]).startswith("sec:")
                                                             else x_["view"][4:], x_["why"]) for x_ in do_))
        self.report["errors"] = []
        for mode_key, errs in (("completeness", errs_c), ("readability", errs_r)):
            how = self.c(mode_key)
            if how == "warn":
                for e_ in errs: self.warn(e_)
            else:
                self.report["errors"] += errs
        self.report["incomplete"] = bool(errs_c) and self.c("completeness") != "warn"
        self.report["unreadable"] = bool(errs_r) and self.c("readability") != "warn"
        self.report["release_ok"] = not self.report["errors"]
        sym = groups
        self.report.update({
            "format": fmt, "scale": scale_text(sc), "k": k, "mode_layout": mode,
            "holes": sum(len(g["pts"]) for g in groups),
            "groups": [(g["label"], g["txt"] + self._side_text(g), len(g["pts"])) for g in sym],
            "group_records": [{"index": g["index"], "label": g["label"], "txt": g["txt"], "type": g["type"],
                               "view": g["view"], "back": g["back"], "n": len(g["pts"])} for g in groups],
            "dims": [(d_["text"], d_["view"]) for d_ in sh.anno()["dims"]],
            "letters": letters, "tt": tt, "tech_char": tc, "anno": sh.anno(), "sheet": (sh.x0, sh.y0, sh.x1, sh.y1),
            "tt_bottom": tt_bot, "tt_top": top_tt, "col_x": col_x, "after_coating": bool(self.star),
            "hatch_material": self.hatch_kind, "view_boxes": boxes, "free_state": self.free,
            "sheet_s": getattr(self, "_sheet_s", None),
        })
        if self.report["incomplete"] and self.c("completeness") == "raise":
            raise DrawingIncomplete(self.report)
        return self.report

    def _completeness_free(self, sh):
        fl = self.flat; fs = self.free
        bm = self.d["views"]["main"]["bb"]
        uf = [_UF(), _UF()]
        for d_ in sh.anno()["dims"]:
            if d_.get("def") and d_["def"][0] in (0, 1): uf[d_["def"][0]].link(d_["def"][1], d_["def"][2])
        out, errs = [], []
        for i, pl in enumerate(fl["loops"]):
            segs = [{"type": "line", "p": [list(pl[j]), list(pl[(j + 1) % len(pl)])]} for j in range(len(pl))]
            reqs = [r_ for r_ in feature_requirements({"z0": 0, "z1": 0, "segs": segs}) if r_["axis"] in (0, 1)]
            items = [{"req": "%s=%s" % (AXIS_NAME[r_["axis"]], num(r_["v"])), "what": r_["what"],
                      "by": "dim" if uf[r_["axis"]].same(r_["v"], bm[r_["axis"]]) else None} for r_ in reqs]
            worst = None if any(it["by"] is None for it in items) else "dim"
            out.append({"feature": "заготовка, контур %d" % (i + 1), "kind": "free_state", "defined_by": worst, "items": items})
        t_ok = bool(fs.get("thickness")) and (fs.get("thickness_mode") == "tt" or bool(fs.get("leader")))
        out.append({"feature": "толщина заготовки", "kind": "free_state", "defined_by": "dim" if t_ok else None,
                    "items": [{"req": "s", "what": "толщина", "by": "dim" if t_ok else None}]})
        for o in out:
            if o["defined_by"] is None:
                errs.append("полнота: %s не определён(а) на чертеже: %s (ГОСТ Р 2.109 п. 6.8)"
                            % (o["feature"], ", ".join(it["req"] for it in o["items"] if it["by"] is None)))
        self.report["completeness"] = out
        return errs

    def _radius_jobs(self, secs):
        fr = self.d["frames"]; tm = fr["main"][2]
        full = self.c("mode") == "full"
        VG = getattr(self, "VG", {})
        plan_imgs = [("main", fr["main"])] + [(s_["key"], s_["frame"]) for s_ in secs
                                             if abs(abs(dot(s_["frame"][2], tm)) - 1) < 1e-6]
        plan_imgs += [(vn, fr[vn]) for xs in getattr(self, "_x_sheets", []) for vn in xs["views"]]
        tt_radii = getattr(self, "_tt_radii", set())
        jobs = []
        self._round = set()
        skip_r = self.c("_debug_no_radius") or []
        for el in self._elements():
            for r_ in el["reqs"]:
                if r_["axis"] != "r": continue
                if any(abs(float(r_["v"][2]) - float(x)) < 0.01 for x in skip_r): continue
                if r_.get("arc"):
                    a_ = r_["arc"]
                    if ("arc", id(a_)) in [j[0] for j in jobs]: continue
                    pl = max(a_["pls"], key=len)
                    ms = [pl[len(pl) // 2], pl[len(pl) // 3], pl[(2 * len(pl)) // 3], pl[len(pl) // 5], pl[(4 * len(pl)) // 5]]
                    jobs.append((("arc", id(a_)), a_["view"], a_["c"], a_["R"], ms, True))
                else:
                    cx, cy, R = r_["v"]
                    ck = tuple(KEY(x) for x in r_["v"])
                    sg = r_.get("seg") or {}
                    if full or ck in [j[0] for j in jobs]: continue
                    if KEY(R) in tt_radii and _rounds_corner(el.get("segs") or [], sg): continue
                    if sg.get("type") == "circle": self._round.add(ck)
                    a0 = sg.get("a0", 0.0); sw = sg.get("sweep", 360.0)
                    ms = [(cx + R * math.cos(math.radians(a0 + sw * f)), cy + R * math.sin(math.radians(a0 + sw * f)))
                          for f in (0.5, 0.33, 0.67, 0.2, 0.8)]
                    for kk, frm in plan_imgs:
                        g = VG.get(kk)
                        if g is None: continue
                        msi = [self._img_pt(frm, q) for q in ms]
                        if self._on_vis(g, msi[0]):
                            jobs.append((ck, kk, self._img_pt(frm, (cx, cy)), R, msi, False)); break
        self._rjobs = jobs

    def _draw_radii(self, sh, Vd, secs, orgs, k):
        drawn, recs, marked = set(), [], set()
        if "_marks_done" not in self.__dict__: self._marks_done = set()
        if "_centre_lines" not in self.__dict__: self._centre_lines = []
        T = sh.thin()
        jobs = getattr(self, "_rjobs", [])

        cpts = dict(getattr(self, "_centre_pts", {}))
        for key, img, c, R, ms, cm in jobs:
            if cm: cpts.setdefault((img, KEY(c[0]), KEY(c[1])), c)
        for (img, kx, ky), q in cpts.items():
            if img not in orgs or (img, kx, ky) in self._marks_done or (img, kx, ky) not in getattr(self, "_centres", set()):
                continue
            self._marks_done.add((img, kx, ky))
            o = orgs[img]; C_ = (o[0] + q[0] * k, o[1] + q[1] * k)

            ext_d = [(ce["a"][0] - ce["b"][0], ce["a"][1] - ce["b"][1]) for ce in getattr(self, "_centre_ext", [])
                     if ce["view"] == img and KEY(ce["b"][0]) == kx and KEY(ce["b"][1]) == ky]
            lines_ = self._image_segments(Vd, orgs, k, secs) + [tuple(map(tuple, s_)) for d_ in sh.anno()["dims"] for s_ in d_["segs"]]
            cont_ = self._contour_segments(Vd, orgs, k, secs)
            ends = []
            for d in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                e = 3.0
                along = any(abs(d[0] * dy_ - d[1] * dx_) < 1e-9 and d[0] * dx_ + d[1] * dy_ > 0 for dx_, dy_ in ext_d)
                if not along and not self.c("_debug_centre_marks_3mm"):
                    for e_ in (3.0, 2.5, 2.0, 1.5, 1.0):
                        if not mark_stroke_findings(C_, d, e_, lines_, cont_):
                            e = e_; break
                ends.append((d, (C_[0] + d[0] * e, C_[1] + d[1] * e)))
            (_, xr), (_, xl), (_, yt), (_, yb) = ends
            sh.line(xl[0], xl[1], xr[0], xr[1], T); sh.line(yb[0], yb[1], yt[0], yt[1], T)
            self._centre_lines += [(xl, xr), (yb, yt)]
            sh.anno().setdefault("centre_marks", []).append({"view": img, "c": C_, "ends": ends})
        segs_img = SegGrid(self._image_segments(Vd, orgs, k, secs), cell=4.0)
        star = getattr(self, "star", "")
        shared = set()
        for key, img, c, R, ms, centre_mark in jobs:
            if img not in orgs or key in shared: continue
            o = orgs[img]
            C_ = (o[0] + c[0] * k, o[1] + c[1] * k)
            txt = ("Ø%s" % num(2 * R) if key in self._round else "R%s" % num(R)) + star
            w = sh.twidth(txt, 3.5) + 2
            best = None
            ib = self.boxes.get(img) if hasattr(self, "boxes") else None
            dims_ = sh.anno()["dims"] + sh.anno().get("ordinates", [])
            for m in ms:
                M_ = (o[0] + m[0] * k, o[1] + m[1] * k)
                L = math.hypot(M_[0] - C_[0], M_[1] - C_[1])
                if L < 1e-6: continue
                d = ((M_[0] - C_[0]) / L, (M_[1] - C_[1]) / L)

                cands = []
                if L >= 8:
                    for f in (0.6, 0.35):
                        cands.append(((M_[0] - d[0] * L * f, M_[1] - d[1] * L * f), math.degrees(math.atan2(d[1], d[0]))))
                outs = [8.0, 14.0, 20.0, 28.0, 36.0, 46.0]
                if ib:
                    for t_ in range(1, 120):
                        q_ = (M_[0] + d[0] * t_, M_[1] + d[1] * t_)
                        if not (ib[0] - 1 <= q_[0] <= ib[2] + 1 and ib[1] - 1 <= q_[1] <= ib[3] + 1):
                            outs += [t_ + 4.0, t_ + 12.0, t_ + 20.0, t_ + 30.0]; break
                for t_ in outs:
                    cands.append(((M_[0] + d[0] * t_, M_[1] + d[1] * t_), math.degrees(math.atan2(-d[1], -d[0]))))
                for Q, ang in cands:
                    for sdir in (1, -1):
                        x0 = Q[0] if sdir > 0 else Q[0] - w
                        sb_ = shelf_base(txt, 3.5)
                        box = (x0 + 1, Q[1] + sb_, x0 + w - 1, Q[1] + sb_ + 3.5)
                        eb = (box[0] - NUM_CLEAR, box[1] - NUM_CLEAR, box[2] + NUM_CLEAR, box[3] + NUM_CLEAR)
                        cost = segs_img.hits(eb) * 10

                        if seg_hits_box(M_, Q, (box[0] - 0.3, box[1] - ink_below(txt, 3.5) - 0.3, box[2] + 0.3, box[3] + 0.3)): cost += 10
                        for d_ in dims_:
                            if boxes_overlap(eb, d_["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in d_["segs"]): cost += 10
                            if any(segments_cross(M_, Q, p_, q_) for p_, q_ in d_["segs"]): cost += 2
                            db = d_["box"]
                            if seg_hits_box(M_, Q, (db[0] - NUM_CLEAR, db[1] - NUM_CLEAR, db[2] + NUM_CLEAR, db[3] + NUM_CLEAR)): cost += 10
                        if ib and boxes_overlap(box, ib): cost += 3
                        for rr in recs:
                            if boxes_overlap(eb, rr["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in rr["segs"]): cost += 10

                            if any(_leaders_meet(M_, Q, p_, q_) for p_, q_ in rr["segs"]): cost += 20
                        sh_seg = ((x0, Q[1]), (x0 + w, Q[1]))
                        if best is not None and cost >= best[0]: continue
                        near_ = {id(s_): s_ for way in ((M_, Q), sh_seg) for s_ in segs_img.along(*way)}.values()
                        cost += 0.5 * sum(1 for a_, b_ in near_ if segments_cross(M_, Q, a_, b_) or segments_cross(sh_seg[0], sh_seg[1], a_, b_))
                        cost += 0.01 * math.hypot(Q[0] - M_[0], Q[1] - M_[1])
                        if best is None or cost < best[0]: best = (cost, Q, ang, sdir, x0, box, M_)
            if best is None: continue
            cost, Q, ang, sdir, x0, box, M_ = best
            sh.line(M_[0], M_[1], Q[0], Q[1], T); sh.arrow(M_[0], M_[1], ang)
            sh.line(x0, Q[1], x0 + w, Q[1], T)
            sh.text(box[0], box[1], txt, 3.5)
            sh.anno()["boxes"].append(("radius", box))
            recs.append({"text": txt, "view": img, "box": box, "segs": [(M_, Q), ((x0, Q[1]), (x0 + w, Q[1]))], "centre": C_})

            for key2, img2, c2, R2, ms2, cm2 in jobs:
                if key2 == key or key2 in shared or img2 != img or KEY(R2) != KEY(R) or cm2: continue
                M2 = (o[0] + ms2[0][0] * k, o[1] + ms2[0][1] * k)
                if math.hypot(M2[0] - M_[0], M2[1] - M_[1]) > 25: continue
                if any(seg_hits_box(M2, Q, (rb[0] - 0.5, rb[1] - 0.5, rb[2] + 0.5, rb[3] + 0.5)) for rb in [r_["box"] for r_ in recs]):
                    continue
                if any(seg_hits_box(M2, Q, (db[0] - NUM_CLEAR, db[1] - NUM_CLEAR, db[2] + NUM_CLEAR, db[3] + NUM_CLEAR))
                       for db in [d_["box"] for d_ in dims_]):
                    continue
                if any(_leaders_meet(M2, Q, p_, q_) for r_ in recs[:-1] for p_, q_ in r_["segs"]):
                    continue
                sh.line(M2[0], M2[1], Q[0], Q[1], T)
                sh.arrow(M2[0], M2[1], math.degrees(math.atan2(M2[1] - Q[1], M2[0] - Q[0])))
                recs[-1]["segs"].append((M2, Q)); shared.add(key2); drawn.add(key2)
            drawn.add(key)
        self._radius_recs = recs

        sh.anno().setdefault("radii", []).extend(
            {"text": r_["text"], "view": r_["view"], "box": r_["box"], "centre": r_["centre"],
             "tips": [s_[0] for i_, s_ in enumerate(r_["segs"]) if i_ != 1]} for r_ in recs)
        self.report.setdefault("radii", []).extend((r_["text"], r_["view"]) for r_ in recs)

        for i, a in enumerate(recs):
            for b in recs[i + 1:]:
                if any(_leaders_meet(p_, q_, c_, d_) for p_, q_ in a["segs"][:1] + a["segs"][2:]
                       for c_, d_ in b["segs"][:1] + b["segs"][2:]):
                    self.report.setdefault("leader_crossings", []).append((a["text"], b["text"], a["view"]))
        return drawn

    def _prepare_flat(self):
        self.flat = None; self.free = None
        fc = self.c("flat"); fs = self.c("free_state")
        if fc:
            try:
                self.flat = load_flat(fc)
            except ContentRuleError:
                raise
            except Exception as e:
                self.warn("развёртка cfg['flat'] не загружена (%s: %s) — не изображена" % (type(e).__name__, e))
            else:
                for n_ in self.flat["notes"]:
                    if "не замкнут" in n_: self.warn(n_)
                    else: self.report["notes"].append(n_)
        if fs and not self.flat:
            self.warn("free_state: нет геометрии заготовки cfg['flat'] — деталь изображена по экспорту")
        elif fs:
            self._enter_free_state({} if fs is True else dict(fs))

    def _enter_free_state(self, fs):
        fl = self.flat; d0 = self.d; self.d0 = d0
        main = {"bb": list(fl["bb"]), "vh": [list(pl) + [pl[0]] for pl in fl["loops"]] + [list(pl) for pl in fl["open"]]}
        used = [n_ for n_, v in (("отверстия", d0.get("holes")), ("уровни", d0.get("levels")),
                                 ("разрезы", self.cfg.get("sections")), ("базы", self.cfg.get("bases"))) if v]
        self.d = {"views": {"main": main}, "frames": {"main": d0["frames"]["main"]}, "holes": [], "levels": [],
                  "bb": None, "sections": {}}
        self.cfg.update({"views": ["main"], "sections": [], "bases": [], "hidden": {"main": False}})
        if used:
            self.report["notes"].append("free_state: %s экспорта описывают форму детали в изделии — на чертеже заготовки "
                                        "в свободном состоянии не используются (ГОСТ Р 2.109 п. 6.8)" % ", ".join(used))
        if self.cfg.get("mode") == "full":
            self.cfg["mode"] = None
            self.report["notes"].append("free_state: mode='full' (eskd_fulldim по видам экспорта) не применяется — виды "
                                        "экспорта показывают форму в изделии; заготовку определяет её контур cfg['flat']")
        vol = d0.get("volume")
        t_calc = vol / fl["area"] if vol and fl["area"] > 1e-9 else None
        t = fs.get("thickness"); src = "cfg"
        if t is None:
            if t_calc is None:
                self.warn("free_state: толщина не задана и не вычисляется (нет объёма экспорта) — не нанесена")
            else:
                t = round(t_calc, 2); src = "объём модели / площадь заготовки"
        elif t_calc and abs(t - t_calc) > 0.02 * t_calc:
            self.warn("free_state: толщина %s мм не совпадает с объёмом модели / площадью заготовки = %s мм — проверить "
                      "модель или заготовку" % (num(t), num(t_calc, 3)))
        dv = fs.get("deformed")
        if dv and dv not in d0.get("views", {}):
            self.warn("free_state: вида «%s» для формы в изделии нет в экспорте — не показана" % dv); dv = None
        reason = None if dv else (
            "форма в изделии не показана: по ГОСТ Р 2.109 п. 6.8 изображение после изменения формы (штрихпунктирная "
            "тонкая с двумя точками) несёт размеры, измеряемые после деформации; у детали их нет — форму в изделии "
            "задают сопрягаемые детали, она показана на сборочном чертеже")
        if reason: self.report["notes"].append(reason)
        if fl["circles"]:
            self.warn("free_state: отверстий заготовки %d — изображены с осями, размеры не нанесены (не поддержано): "
                      "дать в ТТ или по ЭМД" % len(fl["circles"]))
        txts = [it["text"] if isinstance(it, dict) else it for it in (self.cfg.get("tr") or [])]
        if any(re.search(r"разв[её]ртк", s_, re.I) for s_ in txts):
            self.report["notes"].append("free_state: в ТТ «развёртка» — изображение не развёртка, а заготовка в "
                                        "свободном состоянии (ГОСТ Р 2.109 п. 6.8); пункт ТТ стоит переформулировать")
        self.free = {"thickness": t, "thickness_src": src, "thickness_calc": t_calc,
                     "thickness_mode": fs.get("thickness_mode", "leader"), "deformed": dv, "deformed_reason": reason}

    def _fplan_has_ref(self):
        fp = getattr(self, "_fplan", None) or (self._plan_flat() if self.flat and not self.free else None)
        return bool(fp) and any(d_["kind"] in ("developed", "bend") for d_ in fp["dims"])

    def _flat_tt(self, items):
        out = []
        txts = [it["text"] if isinstance(it, dict) else it for it in items]
        fc = self.c("flat") or {}
        if self.flat and not self.free and (fc.get("ref") or self._fplan_has_ref()):
            if not any(re.search(r"для справок", s_, re.I) for s_ in txts):
                out.append({"text": "* Размеры для справок.", "group": "dims"})
            if self.c("after_coating"):
                self.warn("flat ref=True и after_coating: знак «*» означал бы и справочный размер развёртки, и размер "
                          "после покрытия — разведите знаки")
        if self.free and self.free["thickness"] and self.free["thickness_mode"] == "tt":
            out.append({"text": "Толщина %s мм." % num(self.free["thickness"]), "group": "dims"})
        return out

    def _extra_candidates(self):
        base = self._extra_candidates0()
        iso = self.c("iso")
        v = self.d.get("views", {}).get("iso")
        if not iso or self.free or not v or not v.get("vh"):
            if iso and not self.free and not (v and v.get("vh")): self.warn("изометрия: в экспорте нет вида «iso»")
            return base
        self.margins["iso"] = {"l": 3, "r": 3, "t": 3, "b": 3}
        sl = (iso.get("slot", "auto") if isinstance(iso, dict) else "auto")
        slots = ["corner", "below", "extra", "above"] if sl == "auto" else [sl]
        return [lst + [{"key": "iso", "bb": v["bb"], "slot": s_}] for s_ in slots for lst in base]

    def _extra_candidates0(self):
        m = self.margins
        if self.free:
            t = self.free["thickness"]
            if t and self.free["thickness_mode"] == "leader":
                w = _ProbeSheet().twidth("s" + num(t), 3.5) + 2
                m["main"]["r"] = max(m["main"]["r"], 8 + w + 2)
            if self.flat["bends"]:
                m["main"]["r"] = max(m["main"]["r"], 32); m["main"]["t"] = max(m["main"]["t"], 30)
            dv = self.free["deformed"]
            if dv:
                m["deformed"] = {"l": 2, "r": 2, "t": 2, "b": 2}
                return [[{"key": "deformed", "bb": self.d0["views"][dv]["bb"], "slot": "extra"}]]
            return [[]]
        if not self.flat: return [[]]
        fp = self._fplan = self._plan_flat()
        m["flat"] = fp["margins"]
        slot = (self.c("flat") or {}).get("slot", "auto")
        slots = self.FLAT_SLOTS if slot == "auto" else [slot]
        return [[{"key": "flat", "bb": self.flat["bb"], "slot": s_}] for s_ in slots]

    def _flat_vg(self):
        fl = self.flat
        return _VG({"bb": fl["bb"], "vh": [list(pl) + [pl[0]] for pl in fl["loops"]] + [list(pl) for pl in fl["open"]]
                    + [[a, b] for a, b in fl["bends"]]})

    def _plan_flat(self):
        fl = self.flat; fc = self.c("flat") or {}
        bb = fl["bb"]; g = self._flat_vg()
        hb = [b for b in fl["bends"] if abs(b[0][1] - b[1][1]) < 1e-6]
        vb = [b for b in fl["bends"] if abs(b[0][0] - b[1][0]) < 1e-6]
        ob = [b for b in fl["bends"] if b not in hb and b not in vb]
        orient = None if not fl["bends"] else ("h" if hb and not vb and not ob else ("v" if vb and not hb and not ob else "mixed"))
        if ob:
            self.warn("развёртка: %d линий сгиба не параллельны осям — размеры до них не нанесены" % len(ob))
        dims = []
        mode = fc.get("dims", "auto")
        top = lambda: (g.ext_point(0, bb[0], True), g.ext_point(0, bb[2], True))
        bot = lambda: (g.ext_point(0, bb[0], False), g.ext_point(0, bb[2], False))
        left = lambda: (g.ext_point(1, bb[1], False), g.ext_point(1, bb[3], False))
        if mode == "auto":
            if orient == "h":
                dims.append({"pp": top(), "h": True, "side": "t", "kind": "along"})
                dims.append({"pp": left(), "h": False, "side": "l", "kind": "developed"})
                for (a, b) in hb:
                    dims.append({"pp": (g.ext_point(1, bb[1], False), g.ext_point(1, a[1], False)), "h": False,
                                 "side": "l", "kind": "bend"})
            elif orient == "v":
                dims.append({"pp": left(), "h": False, "side": "l", "kind": "along"})
                dims.append({"pp": bot(), "h": True, "side": "b", "kind": "developed"})
                for (a, b) in vb:
                    dims.append({"pp": (g.ext_point(0, bb[0], False), g.ext_point(0, a[0], False)), "h": True,
                                 "side": "b", "kind": "bend"})
            else:
                dims.append({"pp": top(), "h": True, "side": "t", "kind": "along"})
                dims.append({"pp": left(), "h": False, "side": "l", "kind": "along"})
        elif isinstance(mode, (list, tuple)):
            for q in mode:
                p1, p2 = tuple(q["p1"][:2]), tuple(q["p2"][:2])
                h = q.get("horizontal")
                if h is None: h = abs(p2[0] - p1[0]) >= abs(p2[1] - p1[1])
                side = q.get("side") or (("b" if orient == "v" else "t") if h else "l")
                dims.append({"pp": (p1, p2), "h": h, "side": side, "kind": "given", "text": q.get("text")})
        dims = [d_ for d_ in dims if d_["pp"][0] and d_["pp"][1]]
        for d_ in dims:
            p1, p2 = d_["pp"]
            d_["value"] = abs(p2[0] - p1[0]) if d_["h"] else abs(p2[1] - p1[1])
        cnt = {s_: sum(1 for d_ in dims if d_["side"] == s_) for s_ in "ltrb"}
        mg = {s_: (10 + 8 * (n_ - 1) + 7 if n_ else 2) for s_, n_ in cnt.items()}
        shelf = _ProbeSheet().twidth("Линия сгиба", 3.5) + 2
        if orient in ("h", "mixed"): mg["r"] = max(mg["r"], 3 + 4 + shelf + 2)
        if orient == "v": mg["t"] += 3 + 4 + 7 * (len(vb) - 1) + 5
        if fc.get("label", True): mg["t"] += 10
        return {"dims": dims, "orient": orient, "margins": mg}

    def _draw_bends(self, sh, org, k, bends, side):
        T = sh.thin()
        S_ = lambda p: (org[0] + p[0] * k, org[1] + p[1] * k)
        out = []
        ends = []
        for a, b in bends:
            P, Q = S_(a), S_(b)
            L = math.hypot(Q[0] - P[0], Q[1] - P[1])
            if L < 1e-9: continue
            ux, uy = (Q[0] - P[0]) / L, (Q[1] - P[1]) / L

            far_q = (Q[1] if side == "t" else Q[0]) >= (P[1] if side == "t" else P[0])
            A = P if far_q else (P[0] - 3 * ux, P[1] - 3 * uy)
            B = (Q[0] + 3 * ux, Q[1] + 3 * uy) if far_q else Q
            sh.chain_line(A[0], A[1], B[0], B[1], T, two_dots=True)
            E = B if far_q else A
            ends.append((E, {"a": A, "b": B, "flat": (a, b)}))
        if side == "t":
            ends.sort(key=lambda q: -q[0][0])
            for i, (E, rec) in enumerate(ends):
                sh.leader_pos(E[0], E[1], E[0] + 4, E[1] + 4 + 7 * i, "Линия сгиба", size=3.5, end="none", shelf="right")
                rec["leader"] = sh.anno()["leaders"][-1]["box"]; out.append(rec)
        else:
            ends.sort(key=lambda q: q[0][1])
            prev = -1e9
            for E, rec in ends:
                yt = max(E[1] + 4, prev + 7); prev = yt
                sh.leader_pos(E[0], E[1], E[0] + 4, yt, "Линия сгиба", size=3.5, end="none", shelf="right")
                rec["leader"] = sh.anno()["leaders"][-1]["box"]; out.append(rec)
        return out

    def _circle_axes(self, sh, org, k):
        T = sh.thin()
        for cx, cy, r in self.flat["circles"]:
            X, Y, R = org[0] + cx * k, org[1] + cy * k, r * k
            e = R + 3.0
            if 2 * R < 12:
                sh.line(X - e, Y, X + e, Y, T); sh.line(X, Y - e, X, Y + e, T)
            else:
                sh.chain_line(X - e, Y, X + e, Y, T); sh.chain_line(X, Y - e, X, Y + e, T)

    def _draw_flat(self, sh, org, box, k, slot):
        fl = self.flat; fc = self.c("flat") or {}; fp = self._fplan
        S_ = lambda p: (org[0] + p[0] * k, org[1] + p[1] * k)
        for pl in fl["loops"]: sh.poly([S_(p) for p in pl], S, close=True, arcs=True)
        for pl in fl["open"]: sh.poly([S_(p) for p in pl], S, arcs=True)
        self._circle_axes(sh, org, k)
        bends = self._draw_bends(sh, org, k, fl["bends"], "t" if fp["orient"] == "v" else "r")
        finished = [fv for d_ in sh.anno()["dims"] if d_.get("view") != "flat"
                    for fv in [_pnum(d_["text"])] if fv is not None]
        drawn, skipped = [], []
        for d_ in fp["dims"]:
            v = d_["value"]
            txt = num(v)
            if d_["kind"] == "given" and d_.get("text"):
                txt = d_["text"]
                tv = _pnum(txt)
                if tv is None or abs(tv - v) > 0.005 + 1e-6:
                    self.warn("развёртка: размер «%s» не совпадает с геометрией развёртки (%s мм)" % (txt, num(v, 3)))
            if d_["kind"] in ("along",) and any(abs(round(v, 2) - f) < 0.006 for f in finished):
                skipped.append({"text": txt, "kind": d_["kind"],
                                "reason": "есть на изображении готовой детали (ГОСТ Р 2.109 п. 6.7)"})
                continue

            if d_["kind"] in ("developed", "bend") or (d_["kind"] == "given" and fc.get("ref")): txt += "*"
            drawn.append(dict(d_, text=txt))
        per = {}
        for d_ in sorted(drawn, key=lambda q: q["value"]):
            i = per.get(d_["side"], 0); per[d_["side"]] = i + 1
            off = 10 + 8 * i
            at = {"l": box[0] - off, "r": box[2] + off, "b": box[1] - off, "t": box[3] + off}[d_["side"]]
            P1, P2 = S_(d_["pp"][0]), S_(d_["pp"][1])
            sh.dim_linear(P1, P2, 0, d_["text"], horizontal=d_["h"], view="flat", at=at)
        sign = None
        if fc.get("label", True):
            ys = [box[3]] + [q for d_ in sh.anno()["dims"] if d_.get("view") == "flat" for q in (d_["box"][3],)]
            ys += [r_["leader"][3] for r_ in bends if fp["orient"] == "v"]
            sign = unfolded_sign(sh, (box[0] + box[2]) / 2, max(ys) + 4.5)
        else:
            self.warn("развёртка без условного графического обозначения «развернуто» — ГОСТ Р 2.109 п. 6.7 требует его "
                      "над изображением развёртки (кроме развёртки, совмещённой с видом)")
        self.report["flat"] = {
            "slot": slot, "box": box, "org": org, "k": k, "sign": sign, "orient": fp["orient"],
            "bends": bends, "dims": [{"text": d_["text"], "kind": d_["kind"], "value": d_["value"], "side": d_["side"]} for d_ in drawn],
            "skipped": skipped, "geometry": {"bb": fl["bb"], "width": fl["bb"][2] - fl["bb"][0],
                                             "height": fl["bb"][3] - fl["bb"][1], "area": fl["area"],
                                             "circles": len(fl["circles"]), "arcs": len(fl["arcs"]), "src": fl["src"]}}

    def _inside_point(self, fl, k):
        bb = fl["bb"]
        segs = [(pl[i], pl[(i + 1) % len(pl)]) for pl in fl["loops"] for i in range(len(pl))]

        def inside(p):
            c = False
            for a, b in segs:
                if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]): c = not c
            return c

        def dist(p):
            best = 1e9
            for a, b in segs:
                dx, dy = b[0] - a[0], b[1] - a[1]; L2 = dx * dx + dy * dy or 1e-12
                t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
                best = min(best, math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy))
            return best
        for fx, fy in ((0.72, 0.3), (0.6, 0.4), (0.8, 0.2), (0.5, 0.5), (0.3, 0.3), (0.7, 0.7), (0.2, 0.8)):
            p = (bb[0] + (bb[2] - bb[0]) * fx, bb[1] + (bb[3] - bb[1]) * fy)
            if inside(p) and dist(p) * k >= 2.0: return p
        return ((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)

    def _draw_free(self, sh, orgs, boxes, k):
        fl = self.flat; fs = self.free
        org = orgs["main"]; box = boxes["main"]
        self._circle_axes(sh, org, k)
        fs["bends"] = self._draw_bends(sh, org, k, fl["bends"], "r") if fl["bends"] else []
        t = fs["thickness"]
        if t and fs["thickness_mode"] == "leader":
            p = self._inside_point(fl, k)
            X, Y = org[0] + p[0] * k, org[1] + p[1] * k

            yt = max(Y - 6, box[1] + 3) if box[3] - box[1] > 8 else (box[1] + box[3]) / 2
            sh.leader_pos(X, Y, box[2] + 8, yt, "s" + num(t), size=3.5, end="dot", shelf="right")
            fs["leader"] = {"dot": (X, Y), "box": sh.anno()["leaders"][-1]["box"], "text": "s" + num(t)}
            sh.anno()["leaders"][-1].update({"kind": "thickness", "view": "main"})
        dv = fs["deformed"]
        if dv and "deformed" in orgs:
            v = self.d0["views"][dv]; o = orgs["deformed"]
            for key in ("vh", "vo"):
                for pl in v.get(key, []):
                    chain2_poly(sh, [(o[0] + x * k, o[1] + y * k) for x, y in pl])
            fs["deformed_box"] = boxes["deformed"]

    def _hatch_kind(self, tb):
        hm = self.c("hatch_material")
        if hm:
            return hm
        hm = standard().hatching(hatch_material_of(tb.get("material", "")))
        if hm is None:
            name = str(tb.get("material", ""))[:40]
            self._hatch_note = ("материал «%s» программе не знаком" % name if name else "материал не указан") + \
                ": разрезы заштрихованы как металл (ГОСТ 2.306 табл. 1, п. 1)"
            hm = "metal"
        return hm

    def _check_hole_labels(self, sh):
        a = sh.anno()
        segs = [s_ for d_ in a["dims"] for s_ in d_["segs"]]
        others = [d_["box"] for d_ in a["dims"]] + [b for k_, b in a["boxes"] if k_ not in ("hole_no",)]
        bad = []
        for k_, b in a["boxes"]:
            if k_ != "hole_no": continue
            if any(seg_hits_box(p, q, b) for p, q in segs) or any(boxes_overlap(b, o) for o in others):
                bad.append(b)
        if bad:
            self.report["hole_label_late_conflicts"] = len(bad)
            self.warn("%d номеров отверстий задеты размерами / знаками баз / буквами разрезов, нанесёнными после "
                      "них — проверить по листу" % len(bad))

    def _side_text(self, g):
        if g["view"] == "main" and not g["back"]: return ""
        return " (%s%s)" % (self._img_name(g["view"]), ", вход с обратной стороны" if g["back"] else "")

    def _img_name(self, vn, lower=False):
        L = getattr(self, "_view_letters", {}).get(vn)
        nm = ("Вид %s" % L) if L else VIEW_NAME.get(vn, "—")
        return (nm[0].lower() + nm[1:]) if lower else nm

    def _material(self, tb):
        mat = tb.get("material", "")
        if isinstance(mat, dict):
            lines = [mat.get("assortment", ""), mat.get("grade", "")]
            lines = [l_ for l_ in lines if l_]
            tb["material"] = "\n".join(lines)
        else:
            lines = mat.split("\n") if mat else []
        return lines if len(lines) == 2 else None

    def _mass(self, tb):
        mode = self.c("mass_mode")
        if mode == "omit":
            tb["mass"] = ""; return
        m = self.c("mass_kg")
        if m is None: m = _pnum(tb.get("mass", "")) if tb.get("mass") else None
        if m is None: return
        if mode == "auto" and m < 0.1:
            g = m * 1000
            tb["mass"] = "%s г" % num(g, 1 if g < 10 else 0)
        else:
            tb["mass"] = num(m, 3 if m < 1 else 2)

    def _auto_tt(self, groups, bases, coord_rows):
        if not self.c("tt_auto") or not groups: return []
        if getattr(self, "_shelves", False): return self._auto_tt_shelves(groups, bases)
        out = []
        allnums = [n_ for g in groups for n_ in g["nums"]]
        one = len(allnums) == 1
        txt = ("Размеры отверстия %s — по таблице 1" if one else "Размеры отверстий %s — по таблице 1") % _ranges(allnums)
        if coord_rows: txt += ", координаты его оси — по таблице 2" if one else ", координаты их осей — по таблице 2"
        out.append({"text": txt + ".", "group": "dims"})
        mode = self.c("pos_tol_mode")
        if mode in ("tt", "both") and coord_rows:
            byv = {}
            for g in groups:
                if not g["view"]: continue
                v = self._pos_tol_value(g)
                if v: byv.setdefault(v, []).extend(g["nums"])
            if byv:
                bl = self.c("pos_tol_bases")
                if bl is None: bl = [b["letter"] for b in bases]
                parts = []
                for i, (v, ns) in enumerate(sorted(byv.items(), key=lambda q: min(q[1]))):
                    vv = v if v.startswith("Ø") else "Ø" + v
                    if len(ns) == 1: lead = "оси отверстия " if i == 0 else "отверстия "
                    else: lead = "осей отверстий " if i == 0 else "отверстий "
                    parts.append("%s%s — %s мм" % (lead, _ranges(ns), vv))
                s = "Позиционный допуск " + ", ".join(parts)
                if bl: s += " относительно баз " + ", ".join(bl) if len(bl) > 1 else " относительно базы " + bl[0]
                else: self.warn("позиционный допуск задан без баз — задайте cfg['bases'] (ГОСТ Р 2.308 п. 6)")

                s += ("; номинальное расположение оси — по координатам таблицы 2 (теоретически точные размеры)."
                      if len(allnums) == 1 else
                      "; номинальное расположение осей — по координатам таблицы 2 (теоретически точные размеры).")
                if self.c("pos_tol_mmc"): s += " Для осей отверстий установлено требование максимума материала."
                out.append({"text": s, "group": "dims"})
        return out

    def _shelf_mode(self, groups):
        n_min = self.c("hole_table_min")
        if not n_min or self.c("mode") == "full" or not groups: return False
        if sum(len(g["pts"]) for g in groups) >= int(n_min): return False
        return all(g["view"] == "main" and not g["hidden"] and not g["back"] and g["txt"] != SEE_SECTION for g in groups)

    def _shelf_text(self, g):
        n = len(g["pts"])
        return ("%d отв. " % n if n > 1 else "") + g["txt"] + (getattr(self, "star", "") if g["txt"] != SEE_SECTION else "")

    def _auto_tt_shelves(self, groups, bases):
        mode = self.c("pos_tol_mode")
        if mode not in ("tt", "both"): return []
        byv = {}
        for g in groups:
            v = self._pos_tol_value(g)
            if v: byv.setdefault(v, []).append(g)
        if not byv: return []
        bl = self.c("pos_tol_bases")
        if bl is None: bl = [b["letter"] for b in bases]
        n_all = sum(len(g["pts"]) for g in groups)
        parts = []
        for v, gs in byv.items():
            vv = v if v.startswith("Ø") else "Ø" + v
            n = sum(len(g["pts"]) for g in gs)
            what = ", ".join(g["txt"] for g in gs)
            parts.append("%s %s — %s мм" % ("оси отверстия" if n == 1 else "осей отверстий", what, vv))
        s_ = "Позиционный допуск " + ", ".join(parts)
        if bl: s_ += " относительно баз " + ", ".join(bl) if len(bl) > 1 else " относительно базы " + bl[0]
        s_ += ("; номинальное расположение оси — по теоретически точным размерам на изображении." if n_all == 1 else
               "; номинальное расположение осей — по теоретически точным размерам на изображении.")
        if self.c("pos_tol_mmc"): s_ += " Для осей отверстий установлено требование максимума материала."
        return [{"text": s_, "group": "dims"}]

    def _hole_reqs(self):
        out = []
        if not getattr(self, "_shelves", False): return out
        fr = self.d["frames"]["main"]
        for g in getattr(self, "_groups_shelf", []):
            for nn, (x_, y_, h, rec) in zip(g["nums"], g["pts"]):
                if abs(abs(dot(h["a"], fr[2])) - 1) > 1e-6: continue
                c2 = (dot(h["foot"], fr[0]), dot(h["foot"], fr[1]))
                r = max(s_.get("d", 0) for s_ in h["segs"]) / 2
                seg = {"type": "arc", "c": list(c2), "r": r, "a0": 45.0, "sweep": 360.0, "p": [[c2[0] + r, c2[1]], [c2[0] + r, c2[1]]]}
                el = {"feature": "H%d" % nn, "kind": "hole", "reqs": [], "segs": []}
                for ax in (0, 1):
                    el["reqs"].append({"axis": ax, "v": c2[ax], "pts": [], "alt": [], "what": "центр дуги оси отверстия",
                                       "seg": seg, "hole": True})
                out.append(el)
        return out

    def _replace_pos_tol(self, items, auto):
        if not auto: return items
        out = []
        for it in items:
            tx = it["text"] if isinstance(it, dict) else it
            if re.search(r"позиционн\w* допуск", tx, re.I) or re.search(r"координаты осей\W+по таблиц", tx, re.I):
                self.report["notes"].append("пункт ТТ вызывающего заменён генерируемым (ГОСТ Р 2.308 п. 4.10): «%s»" % tx[:90])
                continue
            out.append(it)
        return out

    def _tables(self, groups, coord_rows):
        if not groups or getattr(self, "_shelves", False): return []
        views_used = set((g["view"], g["back"]) for g in groups)
        show_img = len(views_used) > 1 or any(g["back"] or g["view"] != "main" for g in groups)
        show_pt = self.c("pos_tol_mode") in ("both", "table")
        widths = [34, 12, 75]; head = ["Номер отверстия", "Кол.", "Отверстие"]
        if show_img: widths.append(60); head.append("Изображение")
        if show_pt: widths.append(30); head.append("Позиционный допуск, мм")
        rest = column_width() - sum(widths)
        widths[2] += rest
        rows = []
        star = getattr(self, "star", "")
        for g in groups:
            r = [g["label"], len(g["pts"]), g["txt"] + (star if g["txt"] != SEE_SECTION else "")]
            if show_img:
                r.append(self._img_name(g["view"]) + (", вход с обратной стороны" if g["back"] else ""))
            if show_pt: r.append(self._pos_tol_value(g) or "—")
            rows.append(r)

        tw = _ProbeSheet().twidth
        need = lambda j: max(tw(str(r_[j]), 3.5) for r_ in rows) + 2.5
        for j in range(3, len(widths)):
            spare = widths[2] - max(need(2), 30.0)
            grow = min(max(0.0, need(j) - widths[j]), max(0.0, spare))
            widths[j] += grow; widths[2] -= grow
        out = [("holes", "Отверстия", widths, head, rows, 3.5, 7.0, None)]
        if coord_rows:
            nb = 4; cw = [17, 14, 14]
            per = math.ceil(len(coord_rows) / nb)
            if per < 2: nb = max(1, math.ceil(len(coord_rows) / 2)); per = math.ceil(len(coord_rows) / nb)
            f = column_width() / (sum(cw) * nb)
            widths2 = [w_ * f for w_ in cw] * nb; head2 = ["Номер отв.", "X", "Y"] * nb
            rows2 = []
            for i in range(per):
                r = []
                for b in range(nb):
                    j = b * per + i
                    if j < len(coord_rows):
                        q = coord_rows[j]; r += [q[0], num(q[1]), num(q[2])]
                    else: r += ["", "", ""]
                rows2.append(r)
            vs = sorted(set(q[3] for q in coord_rows), key=lambda v: list(VIEW_NAME).index(v))

            lets = {v: self._axis_letters(v) for v in vs}
            used = sorted(set(L_ for v in vs for L_ in lets[v]))
            if len(used) > 2:
                cw = [17, 12, 12, 12]
                f = column_width() / (sum(cw) * nb)
                widths2 = [w_ * f for w_ in cw] * nb; head2 = ["Номер отв."] + used
                head2 = head2 * nb
                rows2 = []
                for i in range(per):
                    r = []
                    for b in range(nb):
                        j = b * per + i
                        if j < len(coord_rows):
                            q = coord_rows[j]; val = dict(zip(lets[q[3]], (num(q[1]), num(q[2]))))
                            r += [q[0]] + [val.get(L_, "—") for L_ in used]
                        else: r += [""] * (1 + len(used))
                    rows2.append(r)
            elif used != ["X", "Y"]:
                head2 = ["Номер отв."] + list(lets[vs[0]])
                head2 = head2 * nb
            dirs = []
            for v in vs:
                o_ = self._view_origin(v); lx, ly = lets[v]
                dirs.append("%s: %s — %s, %s — %s" % (self._img_name(v, True), lx, "вправо" if o_[2] > 0 else "влево",
                                                      ly, "вверх" if o_[3] > 0 else "вниз"))
            same = len(set(d_.split(": ", 1)[1] for d_ in dirs)) == 1
            note = ["Координаты %s — от начала координат, показанного на изображении, на котором отверстие "
                    "изображено окружностью (%s); %s." % (", ".join(used), ", ".join(self._img_name(v, True) for v in vs),
                                                         dirs[0].split(": ", 1)[1] if same else "; ".join(dirs))]
            out.append(("coord", "Координаты осей отверстий, мм", widths2, head2, rows2, 2.5, 5.0, note))
        return out

    def _rec_image(self, sh, key, org, k, kind, box=None, frame=None):
        if frame is None:
            frame = (getattr(self, "_frames_img", None) or {}).get(key) or (self.d.get("frames") or {}).get(key)
        sh.anno().setdefault("images", {})[key] = {
            "org": (float(org[0]), float(org[1])), "k": float(k), "kind": kind,
            "frame": [list(map(float, v_)) for v_ in frame] if frame else None,
            "box": tuple(map(float, box)) if box else None, "free": bool(getattr(self, "free", None)) and key == "main"}

    def _draw_view(self, sh, v, org, k, hidden=True):
        T = sh.thin()
        tr = lambda pts: [(org[0] + x * k, org[1] + y * k) for x, y in pts]
        if hidden:
            for key in ("hh", "ho"):
                for pl in v.get(key, []):
                    sh.poly(tr(pl), T, dash=DASH_HIDDEN, arcs=True)
        for key in ("vh", "vo"):
            for pl in v.get(key, []):
                sh.poly(tr(pl), S, arcs=True)
        for pl in v.get("vs", []):
            sh.poly(tr(pl), T, arcs=True)

    def _draw_section(self, sh, s, orgs, boxes, k, line=True):
        sd = s["data"]; org = orgs[s["key"]]; b = boxes[s["key"]]
        T = sh.thin()
        tr = lambda pts: [(org[0] + x * k, org[1] + y * k) for x, y in pts]
        polys = [tr(pl) for pl in sd.get("hatch", [])]
        for pl in sd.get("hatch", []):
            ring = [tuple(q) for q in pl] + ([tuple(pl[0])] if tuple(pl[0]) != tuple(pl[-1]) else [])
            sg_ = list(zip(ring[:-1], ring[1:]))
            vk_ = [(round(q[0], 3), round(q[1], 3)) for q in ring[:-1]]
            if len(set(vk_)) < len(vk_) or                     any(segments_cross(a[0], a[1], b[0], b[1]) for i_, a in enumerate(sg_) for b in sg_[i_ + 2:]):
                self._geom_errs = getattr(self, "_geom_errs", []) + [
                    "разрез %s–%s: контур сечения самопересекается или проходит вершину дважды — сечение собрано из рёбер неверно, изображение не "
                    "соответствует модели (ГОСТ 2.305 п. 4.7); пересоберите экспорт" % (s["letter"], s["letter"])]
                break
        step = self.c("hatch_step")
        n = sh.hatch_material(polys, getattr(self, "hatch_kind", "metal"), step=step, angle=45, t=T)
        note, self._hatch_note = getattr(self, "_hatch_note", None), None
        if note:
            self.report["notes"].append(note)
        for pl in sd.get("vh", []): sh.poly(tr(pl), S, arcs=True)
        for pl in polys: sh.poly(pl, S, close=True, arcs=True)
        na_, nt_ = draw_section_holes(sh, section_hole_marks(self.d.get("holes") or [], sd, tuple(self.c("h7")), self.cfg), tr, k)
        L = s["letter"]
        lab = "%s–%s" % (L, L)
        yl = b[3] + getattr(self, "_sec_label_y", {}).get(s["key"], 5.0)
        sh.text((b[0] + b[2]) / 2, yl, lab, 7, "center")
        sh.anno()["boxes"].append(("section_label", ((b[0] + b[2]) / 2 - sh.twidth(lab, 7) / 2, yl,
                                                     (b[0] + b[2]) / 2 + sh.twidth(lab, 7) / 2, yl + 7)))
        self._rec_image(sh, s["key"], org, k, "section", b, s["frame"])
        sh.anno().setdefault("labels", []).append({"kind": "section", "text": lab, "letter": L, "image": s["key"],
                                                   "box": ((b[0] + b[2]) / 2 - sh.twidth(lab, 7) / 2, yl,
                                                           (b[0] + b[2]) / 2 + sh.twidth(lab, 7) / 2, yl + 7)})
        self.report.setdefault("sections", []).append({"label": lab, "hatch_strokes": n,
                                                       "hatch_material": getattr(self, "hatch_kind", "metal")})
        if na_: self.report.setdefault("section_holes", []).append({"label": lab, "axes": na_, "threads": nt_})
        if line: self._draw_cut_line(sh, s, orgs, boxes, k)

    def _draw_cut_line(self, sh, s, orgs, boxes, k):
        sd = s["data"]
        L = s["letter"]
        lab = "%s–%s" % (L, L)

        lvn = s["line_view"]
        if lvn not in orgs:
            self.warn("разрез %s: вид для линии сечения «%s» не показан" % (lab, lvn)); return
        r, u, t = self.d["frames"][lvn]
        p, nrm = sd["plane"]
        if abs(dot(nrm, t)) > 1e-6:
            self.warn("разрез %s: секущая плоскость не перпендикулярна виду «%s» — линия сечения не нанесена" % (lab, lvn)); return
        d3 = cross(nrm, t)
        d = (dot(d3, r), dot(d3, u)); Ld = math.hypot(*d); d = (d[0] / Ld, d[1] / Ld)
        p2 = (dot(p, r), dot(p, u))
        bb = boxes[lvn]
        P = (orgs[lvn][0] + p2[0] * k, orgs[lvn][1] + p2[1] * k)

        ts = []
        for i, (lo, hi) in enumerate(((bb[0], bb[2]), (bb[1], bb[3]))):
            if abs(d[i]) > 1e-9:
                ts += [(lo - P[i]) / d[i], (hi - P[i]) / d[i]]
        inside = [tt for tt in ts if all(bb[j] - 1e-6 <= P[j] + tt * d[j] <= bb[j + 2] + 1e-6 for j in (0, 1))]
        if len(inside) < 2: self.warn("разрез %s: линия сечения вне вида" % lab); return
        t0, t1 = min(inside) - 3, max(inside) + 3
        pa = (P[0] + d[0] * t0, P[1] + d[1] * t0); pb_ = (P[0] + d[0] * t1, P[1] + d[1] * t1)
        vt = s["frame"][2]
        vd = (-dot(vt, r), -dot(vt, u)); Lv = math.hypot(*vd) or 1
        avoid, grid = label_obstacles(sh, boxes)
        sh.section_line(pa, pb_, (vd[0] / Lv, vd[1] / Lv), L, avoid=avoid, grid=grid)

    def _draw_view_arrow(self, sh, V, orgs, boxes, k, letter, sheet_no):
        a = self._arrow; vt = a["view"]; av = a["av"]; side = a["side"]
        bb = V[vt]["bb"]; o = orgs[vt]
        n_out = {"l": (-1, 0), "r": (1, 0), "b": (0, -1), "t": (0, 1)}[side]
        lab = "%s (%d)" % (letter, sheet_no)
        w = sh.twidth(lab, 7); h = 7.0
        avoid, grid = label_obstacles(sh, boxes)
        al = 1 - av
        best = None
        for f in (0.3, 0.7, 0.2, 0.8, 0.4, 0.6, 0.1, 0.9, 0.5):
            pt = [0.0, 0.0]; pt[av] = a["val"]; pt[al] = bb[al] + f * (bb[al + 2] - bb[al])
            if not self.VG[vt].on_line(av, a["val"]) or not any(min(p_[al], q_[al]) - 0.01 <= pt[al] <= max(p_[al], q_[al]) + 0.01
                                                               for p_, q_ in self.VG[vt].on_line(av, a["val"])):
                continue
            P = (o[0] + pt[0] * k, o[1] + pt[1] * k)
            tip = (P[0] + n_out[0] * 3, P[1] + n_out[1] * 3)
            tail = (tip[0] + n_out[0] * 10, tip[1] + n_out[1] * 10)
            for c_ in ((tail[0] + n_out[0] * (w / 2 + 1.5) if av == 0 else tail[0], tail[1] + n_out[1] * (h / 2 + 1.5) if av == 1 else tail[1]),
                       (tail[0] - (w / 2 + 2.5) if av == 1 else tail[0], tail[1] + (h / 2 + 2.5) if av == 0 else tail[1]),
                       (tail[0] + (w / 2 + 2.5) if av == 1 else tail[0], tail[1] - (h / 2 + 2.5) if av == 0 else tail[1])):
                box = (c_[0] - w / 2 - 0.5, c_[1] - h / 2 - 0.5, c_[0] + w / 2 + 0.5, c_[1] + h / 2 + 0.5)
                ab = (min(tip[0], tail[0]) - 1.5, min(tip[1], tail[1]) - 1.5, max(tip[0], tail[0]) + 1.5, max(tip[1], tail[1]) + 1.5)
                cost = grid.hits(box) * 3 + grid.hits(ab) * 3 + sum(3 for b_ in avoid if boxes_overlap(box, b_) or boxes_overlap(ab, b_))
                cost += sum(2 for d_ in sh.anno()["dims"] for p_, q_ in d_["segs"] if seg_hits_box(p_, q_, ab) or seg_hits_box(p_, q_, box))
                cost += 0.1 * abs(f - 0.5)
                if best is None or cost < best[0]: best = (cost, tip, tail, c_, box)
        if best is None:
            self.warn("стрелка вида %s: грань не видна на виде «%s» — не нанесена" % (letter, VIEW_NAME.get(vt, vt))); return
        cost, tip, tail, c_, box = best
        T = sh.thin()
        d = (-n_out[0], -n_out[1])
        sh.line(tail[0], tail[1], tip[0] - d[0] * 5, tip[1] - d[1] * 5, T)
        sh.arrow(tip[0], tip[1], math.degrees(math.atan2(d[1], d[0])), L=5.0, W=2 * 5 * math.tan(math.radians(10)))
        sh.text(c_[0] - w / 2, c_[1] - h / 2, lab, 7)
        sh.anno()["boxes"].append(("view_letter", (c_[0] - w / 2, c_[1] - h / 2, c_[0] + w / 2, c_[1] + h / 2)))
        sh.anno().setdefault("labels", []).append({"kind": "view_arrow", "text": lab, "letter": letter, "image": vt,
                                                   "sheet_ref": sheet_no, "tip": tip,
                                                   "box": (c_[0] - w / 2, c_[1] - h / 2, c_[0] + w / 2, c_[1] + h / 2)})
        self.report["view_arrow"] = {"view": vt, "label": lab, "tip": tip, "conflicts": cost}
        if cost >= 3: self.warn("стрелка вида %s на виде «%s» задевает линии или надписи — проверить по листу" % (lab, VIEW_NAME.get(vt, vt)))

    def _draw_ordinates(self, sh, plan, orgs, k):
        star = getattr(self, "star", "")
        T = sh.thin()
        groups = {}
        for q in plan.get("fdims", []):
            if q.get("ordinate") and q["view"] in orgs: groups.setdefault((q["view"], q["side"]), []).append(q)
        recs = sh.anno().setdefault("ordinates", [])
        for (vn, sd), lst in groups.items():
            o = orgs[vn]; q0 = lst[0]; av = q0["axis"]; mx = q0["mx"]
            S_ = lambda p: (o[0] + p[0] * k, o[1] + p[1] * k)
            sgn = 1 if mx else -1
            pos = (o[1] if av == 0 else o[0]) + q0["edge"] * k + sgn * q0["off"]
            al = 0 if av == 0 else 1
            pts = [(S_(q0["pb"]), "0", None)] + [(S_(q["pl"]), q["txt"] + star, q) for q in lst]
            ext = []
            for P, txt, q in pts:
                E = [0.0, 0.0]; E[al] = P[al]; E[1 - al] = pos + sgn * 2.0
                ext.append((P, tuple(E)))
                sh.line(P[0], P[1], E[0], E[1], T)
            vals = [P[al] for P, t_, q in pts]
            a0, a1 = min(vals), max(vals)
            L0 = [0.0, 0.0]; L1 = [0.0, 0.0]; L0[al] = a0; L1[al] = a1; L0[1 - al] = L1[1 - al] = pos
            sh.line(L0[0], L0[1], L1[0], L1[1], T)
            line = (tuple(L0), tuple(L1))
            base_c = pts[0][0][al]
            placed, leads = [], []
            twmax = max(sh.twidth(t_, 3.5) for P_, t_, q_ in pts)
            for i, (P, txt, q) in enumerate(pts):
                if q is not None:
                    tip = [0.0, 0.0]; tip[al] = P[al]; tip[1 - al] = pos
                    d = 1 if P[al] > base_c else -1
                    sh.arrow(tip[0], tip[1], (0 if d > 0 else 180) if al == 0 else (90 if d > 0 else 270))
                tw = sh.twidth(txt, 3.5); h = 3.5
                best = None

                for side_, tier in ((-1, 0), (1, 0), (-1, 1), (1, 1), (-1, 2), (1, 2), (-2, 0), (2, 0), (-3, 0), (3, 0)):
                    to_base = (al == 0 and side_ < 0) or (al == 1 and side_ > 0)
                    off_ = ((shelf_base(txt, h) if to_base else 1.0) + (abs(side_) - 1) * 4.5) * (1 if side_ > 0 else -1)
                    sh_t = tier * (twmax + 2.0)
                    if al == 0:
                        bx0 = P[0] + off_ if side_ > 0 else P[0] + off_ - h
                        by0 = pos + 0.8 + sh_t if sgn > 0 else pos - 0.8 - sh_t - tw
                        box = (bx0, by0, bx0 + h, by0 + tw)
                    else:
                        by0 = (P[1] + off_) if side_ > 0 else (P[1] + off_ - h)
                        bx0 = pos + 0.8 + sh_t if sgn > 0 else pos - 0.8 - sh_t - tw
                        box = (bx0, by0, bx0 + tw, by0 + h)
                    sb = (box[0] - 0.5, box[1] - 0.5, box[2] + 0.5, box[3] + 0.5)
                    n = sum(1 for j, (p_, e_) in enumerate(ext) if seg_hits_box(p_, e_, sb))
                    n += sum(1 for L_ in leads if L_ and seg_hits_box(L_[0], L_[1], sb))
                    n += sum(1 for b_ in placed if boxes_overlap((box[0] - NUM_CLEAR - 0.05, box[1] - NUM_CLEAR - 0.05,
                                                                  box[2] + NUM_CLEAR + 0.05, box[3] + NUM_CLEAR + 0.05), b_))
                    E = ext[i][1]
                    lead = None
                    if tier:
                        F = list(E); F[1 - al] = (box[3] if sgn > 0 else box[1]) if al == 0 else (box[2] if sgn > 0 else box[0])
                        lead = (E, tuple(F))
                    elif abs(side_) > 1:
                        lead = (E, ((box[0] + box[2]) / 2, box[1] - 0.5 if sgn > 0 else box[3] + 0.5) if al == 0 else
                                (box[0] - 0.5 if sgn > 0 else box[2] + 0.5, (box[1] + box[3]) / 2))
                    if lead:
                        n += sum(1 for b_ in placed if seg_hits_box(lead[0], lead[1], (b_[0] - 0.6, b_[1] - 0.6, b_[2] + 0.6, b_[3] + 0.6)))
                        n += 0.1 * (tier + abs(side_))
                    if best is None or n < best[0]: best = (n, box, lead)
                    if n == 0: break
                n, box, jog = best
                if jog: sh.line(jog[0][0], jog[0][1], jog[1][0], jog[1][1], T)
                leads.append(jog)
                if al == 0: sh.text(box[2], box[1], txt, 3.5, angle=90)
                else: sh.text(box[0], box[1], txt, 3.5)
                placed.append(box)
                if q is not None:
                    recs.append({"text": txt, "box": box, "view": vn, "def": q.get("def"), "ext": [ext[i]],
                                 "segs": [ext[i], line] + ([jog] if jog else []), "horizontal": al == 0, "pos": pos,
                                 "ord_base": base_c, "ord_at": P[al],
                                 "a": min(base_c, P[al]), "b": max(base_c, P[al]), "ordinate": True})
                else:
                    recs.append({"text": txt, "box": box, "view": vn, "def": None, "ext": [ext[i]], "segs": [ext[i], line],
                                 "horizontal": al == 0, "pos": pos, "a": base_c, "b": base_c, "ordinate": True})

    def _chamfer_in_contours(self, i):
        eb = self.d.get("edges_blends") or []
        if not isinstance(eb, list) or i >= len(eb): return False
        fs = eb[i].get("faces", [])
        return bool(fs) and all(f.get("orient") == "vertical" for f in fs)

    def _chamfer_face_seg(self, V, VG, e):
        fm = self.d["frames"]["main"]
        for f in e.get("faces", []):
            if (f.get("surf") or "") != "Plane" or not f.get("bb_main") or not f.get("z"): continue
            b_ = f["bb_main"]; z_ = f["z"]
            corners = [[x * fm[0][j] + y * fm[1][j] + z * fm[2][j] for j in range(3)]
                       for x in (b_[0], b_[2]) for y in (b_[1], b_[3]) for z in (z_[0], z_[1])]
            for vn in [x for x in V if x != "main"] + ["main"]:
                g = VG.get(vn); frv = self.d["frames"].get(vn)
                if g is None or frv is None: continue
                pr = [(dot(q, frv[0]), dot(q, frv[1])) for q in corners]
                rect = (min(q[0] for q in pr), min(q[1] for q in pr), max(q[0] for q in pr), max(q[1] for q in pr))
                if min(rect[2] - rect[0], rect[3] - rect[1]) < 1e-3 and max(rect[2] - rect[0], rect[3] - rect[1]) > 3 * float(e.get("size") or 1):
                    continue
                for pl in g.vis:
                    a, b = tuple(pl[0]), tuple(pl[-1])
                    L = math.hypot(b[0] - a[0], b[1] - a[1])
                    if L < 0.2: continue
                    if any(abs((q[0] - a[0]) * (b[1] - a[1]) - (q[1] - a[1]) * (b[0] - a[0])) / L > 0.01 for q in pl): continue
                    sb = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
                    if all(abs(sb[j] - rect[j]) < 0.05 for j in range(4)):
                        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                        cc = ((g.bb[0] + g.bb[2]) / 2, (g.bb[1] + g.bb[3]) / 2)
                        L = math.hypot(b[0] - a[0], b[1] - a[1])
                        nx, ny = (b[1] - a[1]) / L, -(b[0] - a[0]) / L
                        if nx * (mid[0] - cc[0]) + ny * (mid[1] - cc[1]) < 0: nx, ny = -nx, -ny
                        return {"view": vn, "pt": mid, "d": (nx, ny), "a": a, "b": b}
        return None

    def _chamfer_arc(self, V, c_):
        for vn in [x for x in V if x != "main"]:
            arcs = []
            for pl in V[vn].get("vh", []) + V[vn].get("vo", []):
                fc = _fit_circle(pl)
                if fc and fc[3] < 0.01: arcs.append((fc, pl))
            for (f1, p1) in arcs:
                for (f2, p2) in arcs:
                    if abs(f1[2] - f2[2] - c_) < 0.05 and math.hypot(f1[0] - f2[0], f1[1] - f2[1]) < 0.05:
                        m = p1[len(p1) // 2]
                        L = math.hypot(m[0] - f1[0], m[1] - f1[1]) or 1.0
                        angs = [math.atan2(q[1] - f1[1], q[0] - f1[0]) for q in p1]
                        return {"view": vn, "c": (f1[0], f1[1]), "R": f1[2], "c_": c_, "pt": tuple(m), "angs": angs,
                                "d": ((m[0] - f1[0]) / L, (m[1] - f1[1]) / L)}
        return None

    def _draw_chamfer_leaders(self, sh, Vd, orgs, k):
        drawn = set()
        T = sh.thin()
        segs_img = SegGrid(self._image_segments(Vd, orgs, k, []), cell=4.0)
        strokes = []
        if "main" in orgs:
            for (p0_, p1_) in getattr(self, "_traces", []):
                P0 = (orgs["main"][0] + p0_[0] * k, orgs["main"][1] + p0_[1] * k)
                P1 = (orgs["main"][0] + p1_[0] * k, orgs["main"][1] + p1_[1] * k)
                Ld = math.hypot(P1[0] - P0[0], P1[1] - P0[1]) or 1.0
                ux_, uy_ = (P1[0] - P0[0]) / Ld, (P1[1] - P0[1]) / Ld
                strokes += [((P0[0] - ux_ * 2, P0[1] - uy_ * 2), (P0[0] - ux_ * 22, P0[1] - uy_ * 22)),
                            ((P1[0] + ux_ * 2, P1[1] + uy_ * 2), (P1[0] + ux_ * 22, P1[1] + uy_ * 22))]
        for lj in getattr(self, "_chamfer_leaders", []):
            vn = lj["view"]
            if vn not in orgs: continue
            o_ = orgs[vn]
            M_ = (o_[0] + lj["pt"][0] * k, o_[1] + lj["pt"][1] * k)
            txt = star_size(lj["txt"], getattr(self, "star", ""))
            w = sh.twidth(txt, 3.5) + 2
            es_ = bool(lj.get("edge_sign"))
            if es_: w = sh.twidth(txt, 3.5) + 4.5
            if "angs" in lj:
                if self._draw_chamfer_radial(sh, lj, o_, k, txt, segs_img, strokes): drawn.add(lj["blend"])
                continue
            best = None
            base_ang = math.degrees(math.atan2(lj["d"][1], lj["d"][0]))
            for da in (0, 20, -20, 40, -40, 60, -60):
                ang = math.radians(base_ang + da)
                for L in (8.0, 14.0, 20.0, 28.0, 36.0):
                    Q = (M_[0] + L * math.cos(ang), M_[1] + L * math.sin(ang))
                    for right in (math.cos(ang) >= 0, math.cos(ang) < 0):
                        x0 = Q[0] if right else Q[0] - w
                        sb_ = shelf_base(txt, 3.5)
                        box = (x0 + 1, Q[1] + sb_, x0 + w - 1, Q[1] + sb_ + 3.5)
                        if es_: box = (x0 + 1, Q[1] + 1.0, x0 + w - 1, Q[1] + 1.0 + 3.5 + 2.5)
                        eb = (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)

                        if es_: eb = (x0 - 0.8, Q[1] - 1.0, x0 + w + 0.8, box[3] + 1)
                        cost = segs_img.hits(eb) * 10
                        if seg_hits_box(M_, Q, (box[0] - 0.3, box[1] - ink_below(txt, 3.5) - 0.3, box[2] + 0.3, box[3] + 0.3)): cost += 10

                        cost += sum(10 for rr in getattr(self, "_radius_recs", []) for p_, q_ in rr.get("segs", [])
                                    if seg_hits_box(p_, q_, eb) or segments_cross(M_, Q, p_, q_))
                        cost += sum(10 for d_ in sh.anno()["dims"] if boxes_overlap(eb, d_["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in d_["segs"]))

                        cost += sum(10 for d_ in sh.anno()["dims"] if seg_hits_box(M_, Q, (d_["box"][0] - 1, d_["box"][1] - 1, d_["box"][2] + 1, d_["box"][3] + 1)))
                        cost += sum(2 for d_ in sh.anno()["dims"] for p_, q_ in d_["segs"] if segments_cross(M_, Q, p_, q_))
                        cost += sum(10 for kind, b_ in sh.anno()["boxes"] if boxes_overlap(eb, b_))
                        cost += sum(10 for p_, q_ in strokes if seg_hits_box(p_, q_, eb) or segments_cross(M_, Q, p_, q_))
                        cost += 0.5 * sum(1 for a_, b_ in segs_img.segs if segments_cross(M_, Q, a_, b_)) + 0.02 * L + 0.01 * abs(da)
                        if best is None or cost < best[0]: best = (cost, Q, right, x0, box)
            cost, Q, right, x0, box = best
            sh.line(M_[0], M_[1], Q[0], Q[1], T)
            sh.arrow(M_[0], M_[1], math.degrees(math.atan2(M_[1] - Q[1], M_[0] - Q[0])))
            sh.line(x0, Q[1], x0 + w, Q[1], T)
            if es_:
                cx_, cy_ = box[0], box[1]
                sh.line(cx_, cy_, cx_, box[3], T); sh.line(cx_, cy_, box[2], cy_, T)
                sh.text(cx_ + 1.3, cy_ + 1.3, txt, 3.5)
            else:
                sh.text(box[0], box[1], txt, 3.5)
            sh.anno()["boxes"].append(("chamfer", box))
            sh.anno().setdefault("chamfer_leaders", []).append({"text": txt, "view": vn, "tips": [M_], "box": box,
                                                                "edge_sign": es_, "radial": False, "blend": lj["blend"]})
            self._radius_recs = list(getattr(self, "_radius_recs", [])) + [{"text": txt, "view": vn, "box": box,
                                                                             "segs": [(M_, Q), ((x0, Q[1]), (x0 + w, Q[1]))]}]
            drawn.add(lj["blend"])
        return drawn

    def _draw_chamfer_radial(self, sh, lj, o_, k, txt, segs_img, strokes):
        T = sh.thin(); AL = sh.ARROW_L; h = 3.5
        C_ = (o_[0] + lj["c"][0] * k, o_[1] + lj["c"][1] * k)
        Ro, Ri = lj["R"] * k, (lj["R"] - lj["c_"]) * k
        tw = sh.twidth(txt, h)
        a_ = sorted(lj["angs"]); lo, hi = a_[0], a_[-1]
        if hi - lo > math.pi: lo, hi = min(x for x in a_ if x > 0), max(x for x in a_ if x < 0) + 2 * math.pi
        best = None
        for j in range(1, 12):
            th = lo + (hi - lo) * j / 12.0
            u = (math.cos(th), math.sin(th))
            if abs(u[0]) < 0.5: continue
            Pi = (C_[0] + u[0] * Ri, C_[1] + u[1] * Ri); Po = (C_[0] + u[0] * Ro, C_[1] + u[1] * Ro)
            for outward in (True, False):
                base, dv = (Po, u) if outward else (Pi, (-u[0], -u[1]))
                s0 = (base[0] + dv[0] * (AL + 1), base[1] + dv[1] * (AL + 1))
                s1 = (s0[0] + dv[0] * tw, s0[1] + dv[1] * tw)
                if s1[0] < s0[0]: s0, s1 = s1, s0
                at = math.atan2(s1[1] - s0[1], s1[0] - s0[0])
                nx, ny = -math.sin(at), math.cos(at)
                gd = shelf_base(txt, h)
                org = (s0[0] + nx * gd, s0[1] + ny * gd)
                cs = [(org[0] + math.cos(at) * p_ + nx * q_, org[1] + math.sin(at) * p_ + ny * q_) for p_ in (0, tw) for q_ in (0, h)]
                box = (min(c[0] for c in cs), min(c[1] for c in cs), max(c[0] for c in cs), max(c[1] for c in cs))
                L_end = AL + 1 + tw + 0.5
                tail = (base[0] + dv[0] * L_end, base[1] + dv[1] * L_end)
                other = Pi if outward else Po
                head = (other[0] - dv[0] * (AL + 2), other[1] - dv[1] * (AL + 2))
                eb = (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)
                cost = segs_img.hits(eb) * 10
                cost += sum(10 for d_ in sh.anno()["dims"] if boxes_overlap(eb, d_["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in d_["segs"]))
                cost += sum(2 for d_ in sh.anno()["dims"] for p_, q_ in d_["segs"] if segments_cross(head, tail, p_, q_))
                cost += sum(10 for kind, b_ in sh.anno()["boxes"] if boxes_overlap(eb, b_))
                cost += sum(10 for p_, q_ in strokes if seg_hits_box(p_, q_, eb) or segments_cross(head, tail, p_, q_))
                cost += 0.5 * sum(1 for a2, b2 in segs_img.segs if segments_cross(head, tail, a2, b2))
                cost += 0.02 * abs(math.degrees(at))
                if best is None or cost < best[0]: best = (cost, Pi, Po, u, head, tail, org, at, box)
        if best is None:
            self.warn("фаска B%d: на «%s» нет радиуса в пределах 60° от горизонтали — размер катета не нанесён" % (
                lj["blend"] + 1, VIEW_NAME.get(lj["view"], lj["view"])))
            return False
        cost, Pi, Po, u, head, tail, org, at, box = best
        sh.line(head[0], head[1], tail[0], tail[1], T)
        ang = math.degrees(math.atan2(u[1], u[0]))
        sh.arrow(Pi[0], Pi[1], ang); sh.arrow(Po[0], Po[1], ang + 180)
        sh.text(org[0], org[1], txt, h, angle=math.degrees(at))
        sh.anno()["boxes"].append(("chamfer", box))
        sh.anno().setdefault("chamfer_leaders", []).append({"text": txt, "view": lj["view"], "tips": [Pi, Po], "box": box,
                                                            "edge_sign": False, "radial": True, "blend": lj["blend"],
                                                            "centre": C_})
        self._radius_recs = list(getattr(self, "_radius_recs", [])) + [{"text": txt, "view": lj["view"], "box": box,
                                                                         "segs": [(head, tail)]}]
        return True

    def _cut_traces(self, secs):
        out = []
        for s in secs:
            tr = ((s.get("data") or {}).get("trace") or {}).get("main")
            if tr and s.get("line_view", "main") == "main": out.append(tr)
        if self.c("mode") == "full":
            mine = set(x.get("name") for x in (self.c("sections") or []))
            for nm, sd_ in (self.d.get("sections") or {}).items():
                tr = (sd_.get("trace") or {}).get("main") if isinstance(sd_, dict) else None
                if tr and nm not in mine: out.append(tr)
        return out

    def _plan_chamfers(self, V, VG, traces=()):
        out = []
        self._chamfer_leaders = []
        self._chamfer_need = {}
        self.report["chamfers"] = []
        eb = self.d.get("edges_blends") or []
        if not isinstance(eb, list) or self.c("_debug_no_chamfer"): return out
        for i, e in enumerate(eb):
            if e.get("kind") != "chamfer" or not e.get("size"): continue
            faces = e.get("faces", [])
            if faces and all((f.get("surf") or "") in SPLINE_SURF for f in faces): continue
            if e.get("size2") or (e.get("angle") and abs(float(e["angle"]) - 45.0) > 1e-6): continue

            if self.c("mode") == "full" and faces and all(f.get("orient") == "vertical" for f in faces): continue
            c_ = float(e["size"])
            n_ = _chamfer_count(e)
            txt = ("%d фаски " % n_ if n_ in (2, 3, 4) else ("%d фасок " % n_ if n_ > 4 else "")) + "%s×45°" % num(c_)
            tw_ = _ProbeSheet().twidth(txt + "*", 3.5) + 2.0
            best = None
            for vn in ["main"] + [x for x in V if x != "main"]:
                g = VG.get(vn)
                if g is None: continue
                for a, b in g.segs:
                    dx, dy = b[0] - a[0], b[1] - a[1]
                    if abs(abs(dx) - c_) > 0.02 or abs(abs(dy) - c_) > 0.02: continue
                    for av in (0, 1):
                        o = 1 - av; bbv = g.bb
                        for mx in (True, False):
                            edge = bbv[2 + o] if mx else bbv[o]
                            n = 0; L_ = 0.0
                            for pp in (a, b):
                                far = list(pp); far[o] = edge + (3 if mx else -3)
                                n += g.n_crosses(pp, tuple(far)); L_ += abs(far[o] - pp[o])
                            ns = 0
                            if vn == "main":
                                kp_ = self.cfg.get("min_scale") or 1.0
                                lo_, hi_ = min(a[av], b[av]) - (7.0 + tw_) / kp_, max(a[av], b[av]) + (7.0 + tw_) / kp_
                                for (p0_, p1_) in traces:
                                    if abs(p0_[av] - p1_[av]) > 1e-6 or abs(p0_[o] - p1_[o]) < 1e-6: continue
                                    if lo_ <= p0_[av] <= hi_: ns += 1
                            cost = 10 * n + 100 * ns + L_ / max(1.0, bbv[2 + o] - bbv[o]) + (0 if vn == "main" else 0.5)
                            if best is None or cost < best[0]:
                                pa, pb = (a, b) if a[av] <= b[av] else (b, a)
                                best = (cost, vn, pa, pb, av, mx, edge, ns)
                if best and vn == "main" and best[0] < 10: break
            if best is None:
                lj = self._chamfer_arc(V, c_)
                if lj:
                    lj.update({"blend": i, "txt": txt})
                    self._chamfer_leaders.append(lj)
                    self.report.setdefault("chamfers", []).append({"blend": i, "text": txt, "view": lj["view"], "radial": True})
                    continue

                fs = self._chamfer_face_seg(V, VG, e)
                es = self._edge_sign_of(e) if fs else None
                if es is not None:
                    lj = dict(fs, blend=i, txt=num(es["legs"][0]), edge_sign=True)
                    self._chamfer_leaders.append(lj)
                    self.report.setdefault("chamfers", []).append({"blend": i, "text": "знак кромки %s" % lj["txt"],
                                                                   "view": fs["view"], "edge_sign": True})
                    rep_ = "B%d: фаска %s — катеты до точки на дуге (рис. 58 в) → знак кромки %s (ГОСТ Р 2.109-2023 п. 5.14, рис. 3)" % (
                        i + 1, e.get("feature"), lj["txt"])
                    if rep_ not in self._fsrc()["replaced"]: self._fsrc()["replaced"].append(rep_)
                    continue
                if fs:
                    vn = fs["view"]; g = VG[vn]
                    pa_, pb_ = fs["a"], fs["b"]
                    if n_ > 1:
                        self.warn("фаска B%d: %d одинаковых фасок не под 45° — количество по п. 5.45 не указано, "
                                  "размеры по рис. 58 в у одной" % (i + 1, n_))
                    for av in (0, 1):
                        span = abs(pb_[av] - pa_[av])
                        if span < 0.01: continue
                        o = 1 - av; bbv = g.bb; sbest = None
                        for mx in (True, False):
                            edge = bbv[2 + o] if mx else bbv[o]
                            n = 0; L_ = 0.0
                            for pp in (pa_, pb_):
                                far = list(pp); far[o] = edge + (3 if mx else -3)
                                n += g.n_crosses(pp, tuple(far)); L_ += abs(far[o] - pp[o])
                            cost = 10 * n + L_ / max(1.0, bbv[2 + o] - bbv[o])
                            if sbest is None or cost < sbest[0]: sbest = (cost, mx, edge)
                        _, mx, edge = sbest
                        lo_, hi_ = (pa_, pb_) if pa_[av] <= pb_[av] else (pb_, pa_)

                        def slide(pp):
                            for a2, b2 in g.on_line(av, pp[av]):
                                if min(a2[o], b2[o]) - 1e-3 <= pp[o] <= max(a2[o], b2[o]) + 1e-3:
                                    q_ = g.ext_point(av, pp[av], mx)
                                    if q_ and ((q_[o] > pp[o]) if mx else (q_[o] < pp[o])): return tuple(q_)
                            return tuple(pp)
                        lo_, hi_ = slide(lo_), slide(hi_)
                        sd = ("r" if mx else "l") if av == 1 else ("t" if mx else "b")
                        out.append({"view": vn, "side": sd, "axis": av, "mx": mx, "pl": tuple(hi_), "pb": tuple(lo_),
                                    "edge": edge, "off": 10, "txt": num(span), "span": span, "def": None, "chamfer": i})
                        self._chamfer_need[i] = self._chamfer_need.get(i, 0) + 1
                    self.report.setdefault("chamfers", []).append({"blend": i, "text": "рис. 58 в", "view": vn, "size": num(c_)})
                continue
            cost, vn, pa, pb, av, mx, edge, ns = best
            if ns:
                self.warn("фаска B%d: размер катета пересекает штрих линии сечения на «%s» — проверить по листу" % (
                    i + 1, VIEW_NAME.get(vn, vn)))
            sd = ("r" if mx else "l") if av == 1 else ("t" if mx else "b")
            out.append({"view": vn, "side": sd, "axis": av, "mx": mx, "pl": tuple(pb), "pb": tuple(pa), "edge": edge,
                        "off": 10, "txt": txt, "span": c_, "def": None, "chamfer": i})
            self.report.setdefault("chamfers", []).append({"blend": i, "text": txt, "view": vn})
        return out

    def _draw_counts(self, sh, Vd, secs, orgs, k):
        drawn = set()
        fr = self.d["frames"]; tm = fr["main"][2]
        imgs = [("main", fr["main"])] + [(s_["key"], s_["frame"]) for s_ in secs if abs(abs(dot(s_["frame"][2], tm)) - 1) < 1e-6]
        imgs += [(vn, fr[vn]) for xs in getattr(self, "_x_sheets", []) for vn in xs["views"]]
        feats = {"F%d" % f["id"]: f for f in (self.d.get("contours") or {}).get("features", [])}
        segs_img = SegGrid(self._image_segments(Vd, orgs, k, secs), cell=4.0)
        for g in getattr(self, "_groups", []):
            f = feats.get(g["rep"])
            if not f: continue
            ln = next((s_ for s_ in f["segs"] if s_["type"] == "line" and not s_.get("approx")), None)
            if not ln: continue
            mid = ((ln["p"][0][0] + ln["p"][1][0]) / 2, (ln["p"][0][1] + ln["p"][1][1]) / 2)
            img = next((kk for kk, frm in imgs if kk in getattr(self, "VG", {}) and self._on_vis(self.VG[kk], self._img_pt(frm, mid))), None)
            if img is None or img not in orgs: continue
            frm = dict(imgs)[img]; o = orgs[img]
            b = f["bb"]; c = self._img_pt(frm, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
            P = (o[0] + c[0] * k, o[1] + c[1] * k)
            lab = count_words(g["n"], g["kind"])
            w = sh.twidth(lab, 3.5) + 2
            ib = self.boxes.get(img) if hasattr(self, "boxes") and img in self.boxes else None
            best = None
            for ang in (45, 135, -45, -135, 60, 120, -60, -120):
                for L in (12.0, 20.0, 30.0):
                    Q = (P[0] + L * math.cos(math.radians(ang)), P[1] + L * math.sin(math.radians(ang)))
                    right = math.cos(math.radians(ang)) >= 0
                    x0 = Q[0] if right else Q[0] - w
                    sb_ = shelf_base(lab, 3.5)
                    box = (x0, Q[1] + sb_, x0 + w, Q[1] + sb_ + 3.5)
                    eb = (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)
                    cost = segs_img.hits(eb) * 10
                    cost += sum(10 for d_ in sh.anno()["dims"] + sh.anno().get("ordinates", []) if boxes_overlap(eb, d_["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in d_["segs"]))
                    cost += sum(10 for kind, b_ in sh.anno()["boxes"] if boxes_overlap(eb, b_))
                    cost += sum(2 for d_ in sh.anno()["dims"] for p_, q_ in d_["segs"] if segments_cross(P, Q, p_, q_))
                    cost += 0.02 * L
                    if best is None or cost < best[0]: best = (cost, Q, right)
            cost, Q, right = best
            sh.leader_pos(P[0], P[1], Q[0], Q[1], lab, size=3.5, end="dot", shelf="right" if right else "left")
            lb = sh.anno()["leaders"][-1]["box"]
            sh.anno()["leaders"][-1].update({"kind": "count", "view": img, "n": g["n"], "rep": g["rep"]})
            sh.anno()["boxes"].append(("count", lb))
            self.report.setdefault("counts", []).append((lab, g["rep"], img))
            drawn.add(g["rep"])
        return drawn

    def _render_extra_sheet(self, doc, tb, total, k1, fmt1, plan, groups, xs, letter):
        k = (xs["scale"][0] / xs["scale"][1]) if xs.get("scale") else k1
        V2 = {vn: self.d["views"][vn] for vn in xs["views"]}
        m = self.margins
        G = self.c("gap")
        widths = [(V2[vn]["bb"][2] - V2[vn]["bb"][0]) * k + m[vn]["l"] + m[vn]["r"] for vn in V2]
        heights = [(V2[vn]["bb"][3] - V2[vn]["bb"][1]) * k + m[vn]["t"] + 15 + m[vn]["b"] for vn in V2]
        tw = sum(widths) + G * (len(V2) - 1); th = max(heights)
        fmt = xs.get("format")
        if not fmt:
            fmt = fmt1
            for f_ in self.c("formats"):
                fd_ = field_of(frame_of(f_))
                if tw <= fd_[2] - fd_[0] and th <= fd_[3] - fd_[1] - block_size("text2")[1]:
                    fmt = f_; break
        sh = doc.new(fmt, fmt != "A4", "text2", dict(tb, graphic=True), xs["no"], total)
        T = sh.thin()
        fx0, fy0, fx1, fy1 = field_of((sh.x0, sh.y0, sh.x1, sh.y1))
        fy0 += block_size("text2")[1]
        if tw > fx1 - fx0 or th > fy1 - fy0:
            self.warn("лист %d: изображения %.0f×%.0f мм с размерами не помещаются в поле формата %s (%.0f×%.0f) при "
                      "масштабе листа 1 — задайте extra_sheets[i]['format'] или 'scale'" % (xs["no"], tw, th, fmt, fx1 - fx0, fy1 - fy0))
        x = fx0 + max(0.0, (fx1 - fx0 - tw) / 2)
        orgs, boxes = {}, {}
        for vn, wd, ht in zip(V2, widths, heights):
            bb = V2[vn]["bb"]
            X0 = x + m[vn]["l"]; Y0 = fy0 + max(0.0, (fy1 - fy0 - th) / 2) + m[vn]["b"] + (th - ht) / 2
            orgs[vn] = (X0 - bb[0] * k, Y0 - bb[1] * k)
            boxes[vn] = (X0, Y0, X0 + (bb[2] - bb[0]) * k, Y0 + (bb[3] - bb[1]) * k)
            x += wd + G
        S_ = lambda vn, p: (orgs[vn][0] + p[0] * k, orgs[vn][1] + p[1] * k)
        for vn in V2:
            self._draw_view(sh, V2[vn], orgs[vn], k, hidden="")
            self._rec_image(sh, vn, orgs[vn], k, "view", boxes[vn])

        fr = self.d["frames"]
        self._hole_circles, self._centre_lines = [], []
        for vn in V2:
            t_v = fr[vn][2]
            for g in groups:
                if g["view"] in V2: continue
                for (x_, y_, h, rec) in g["pts"]:
                    if abs(abs(dot(h["a"], t_v)) - 1) > 1e-6: continue
                    if not (rec.get("through") or g["back"]): continue
                    X, Y = S_(vn, (dot(h["foot"], fr[vn][0]), dot(h["foot"], fr[vn][1])))
                    R = max([s_.get("d", 0) / 2 for s_ in h["segs"]]) * k
                    self._hole_circles.append((X, Y, R))

                    if rec.get("dnom") and (g["back"] or rec.get("through")):
                        r_thr = max(rec["dnom"] / 2 * k, rec["dmin"] / 2 * k + 0.8)
                        sh.arc(X, Y, r_thr, 100, 270, T)
                        R = max(R, r_thr)
                    e = R + 3.0
                    if 2 * R < 12: sh.line(X - e, Y, X + e, Y, T); sh.line(X, Y - e, X, Y + e, T)
                    else: sh.chain_line(X - e, Y, X + e, Y, T); sh.chain_line(X, Y - e, X, Y + e, T)
                    self._centre_lines += [((X - e, Y), (X + e, Y)), ((X, Y - e), (X, Y + e))]

        saved_ms = getattr(self, "_marker_segs", None); self._marker_segs = []
        b3 = self._bases3()
        for vn in V2:
            am = _ax_map(fr[vn], fr["main"])
            if am[0] is None or am[1] is None or sorted((am[0][0], am[1][0])) != [0, 1]: continue
            bbv = V2[vn]["bb"]; sgn = []
            for av in (0, 1):
                ax, sg = am[av]
                ib = sg * b3[ax]
                corner = 1 if abs(ib - bbv[av]) < 1e-3 else (-1 if abs(ib - bbv[av + 2]) < 1e-3 else 0)
                sgn.append(corner if corner == sg else 0)
            if 0 in sgn: continue
            self._coord_marker(sh, vn, V2[vn], orgs[vn], k, sx=sgn[0], sy=sgn[1])
        x_marker_segs = self._marker_segs
        star = getattr(self, "star", "")
        self._draw_ordinates(sh, plan, orgs, k)
        for q in plan.get("fdims", []):
            vn = q["view"]
            if vn not in orgs or q.get("ordinate"): continue
            pl, pb = S_(vn, q["pl"]), S_(vn, q["pb"])
            txt = self._number_text(q["txt"], star, q)
            if q.get("inside"):
                rec_ = sh.dim_linear(pb, pl, 1e-9, txt, horizontal=(q["axis"] == 0), view=vn)
                rec_["def"] = q.get("def"); rec_["inside"] = True
                continue
            if q["axis"] == 1:
                edge = orgs[vn][0] + q["edge"] * k
                rec_ = sh.dim_linear(pb, pl, 0, txt, horizontal=False, view=vn, at=edge + q["off"] if q["mx"] else edge - q["off"],
                                     text_at=self._text_at(q, vn, False), text_c=self._text_c(q, vn, False, orgs, k))
            else:
                edge = orgs[vn][1] + q["edge"] * k
                rec_ = sh.dim_linear(pb, pl, 0, txt, horizontal=True, view=vn, at=edge + q["off"] if q["mx"] else edge - q["off"],
                                     text_at=self._text_at(q, vn, True), text_c=self._text_c(q, vn, True, orgs, k))
            rec_["def"] = q.get("def")
            if q.get("chamfer") is not None: rec_["chamfer"] = q["chamfer"]
        own_g = [g for g in groups if g["view"] in V2]
        if own_g:
            hl0 = list(self.report.get("hole_label_conflicts") or [])
            self._draw_holes(sh, own_g, V2, orgs, k, reset=False)
            self.report["hole_label_conflicts"] = hl0 + list(self.report.get("hole_label_conflicts") or [])
        saved_boxes = self.boxes; self.boxes = dict(boxes)
        rd = self._draw_radii(sh, V2, [], orgs, k)
        cd = self._draw_counts(sh, V2, [], orgs, k)
        self.boxes = saved_boxes
        for vn in V2:
            b = boxes[vn]
            lab = "%s (1)" % letter
            wl = sh.twidth(lab, 7)
            tops = [q["off"] for q in plan.get("fdims", []) if q["view"] == vn and q["side"] == "t"]
            yl = b[3] + (m[vn]["t"] + 2.0 if tops else 5.0)
            sh.text((b[0] + b[2]) / 2 - wl / 2, yl, lab, 7)
            sh.anno()["boxes"].append(("view_label", ((b[0] + b[2]) / 2 - wl / 2, yl, (b[0] + b[2]) / 2 + wl / 2, yl + 7)))
            sh.anno().setdefault("labels", []).append({"kind": "view_label", "text": lab, "letter": letter, "image": vn,
                                                       "box": ((b[0] + b[2]) / 2 - wl / 2, yl, (b[0] + b[2]) / 2 + wl / 2, yl + 7)})
        self._marker_segs = x_marker_segs
        errs = self._readability(sh, V2, orgs, k, boxes, [])
        self._marker_segs = saved_ms
        self.report.setdefault("extra_sheets", []).append({"no": xs["no"], "format": fmt, "scale": scale_text((1, 1)) if k == 1 else k,
                                                            "views": list(V2), "label": "%s (1)" % letter, "view_boxes": boxes,
                                                            "anno": sh.anno(), "k": k, "sheet": (sh.x0, sh.y0, sh.x1, sh.y1)})
        return sh, rd, cd, errs

    def _draw_holes(self, sh, groups, V, orgs, k, reset=True):
        T = sh.thin()
        fr = self.d["frames"]
        marks = []
        crosses = {}
        if reset: self._hole_circles, self._centre_lines = [], []
        for g in groups:
            vn = g["view"]
            if not vn or vn not in orgs: continue
            for nn, (x, y, h, rec) in zip(g["nums"], g["pts"]):
                org = orgs[vn]
                px, py = self.project_pt(h["foot"], vn)
                X, Y = org[0] + px * k, org[1] + py * k
                ds = sorted(set([round(s["d"], 3) for s in h["segs"] if s["kind"] == "cyl"]))

                r_thr = max(rec["dnom"] / 2 * k, rec["dmin"] / 2 * k + 0.8) if rec["dnom"] else 0
                if g["hidden"]:
                    R = max(rec["dmax"] / 2 * k, r_thr)
                    if not self.hidden(vn):
                        for dd in ds: sh.circle(X, Y, dd / 2 * k, T, dash=DASH_HIDDEN)
                    if rec["dnom"]: sh.circle(X, Y, r_thr, T, dash=DASH_HIDDEN)
                else:
                    facing_t = rec["te"] if not g["back"] else rec["tf"]
                    d_face = rec["d_te"] if facing_t == rec["te"] else rec["d_tf"]
                    R = max(d_face / 2 * k, r_thr)
                    if g["back"] and not self.hidden(vn):
                        for dd in ds:
                            if dd > d_face + 1e-3: sh.circle(X, Y, dd / 2 * k, T, dash=DASH_HIDDEN)
                        if rec["d_te"] > d_face + 1e-3 and rec["d_te"] not in ds:
                            sh.circle(X, Y, rec["d_te"] / 2 * k, T, dash=DASH_HIDDEN)
                    if rec["dnom"]:
                        sh.arc(X, Y, r_thr, 100, 270, T)
                e = R + 3.0

                ck = (vn, round(X / 0.8), round(Y / 0.8))
                if ck not in crosses or R > crosses[ck][2]: crosses[ck] = (X, Y, R)
                marks.append((vn, X, Y, R, str(nn), e))

                sh.anno().setdefault("hole_marks", []).append({"view": vn, "c": (X, Y), "num": str(nn), "group": g["index"],
                                                               "label": g["label"], "back": bool(g["back"]),
                                                               "hidden": bool(g["hidden"]), "axis": tuple(h["a"]),
                                                               "span": (h["tmin"], h["tmax"])})
        for vn_, X, Y, R, lab_, e_ in marks:
            self._hole_circles.append((X, Y, R))
        for X, Y, R in crosses.values():
            e = R + 3.0
            self._centre_lines += [((X - e, Y), (X + e, Y)), ((X, Y - e), (X, Y + e))]
            if 2 * R < 12:
                sh.line(X - e, Y, X + e, Y, T); sh.line(X, Y - e, X, Y + e, T)
            else:
                sh.chain_line(X - e, Y, X + e, Y, T); sh.chain_line(X, Y - e, X, Y + e, T)
        side = self._side_axes(groups, V, orgs, k) if self.c("side_axes") else []
        if getattr(self, "_shelves", False):
            self._shelf_args = (groups, marks, V, orgs, k, side)
        else:
            self._place_hole_numbers(sh, marks, V, orgs, k, side)
        for P0, P1 in side:
            sh.chain_line(P0[0], P0[1], P1[0], P1[1], T)
            self._centre_lines.append((P0, P1))

    def _place_hole_numbers(self, sh, marks, V, orgs, k, side_axes=()):
        grids = {}
        for vn in set(m[0] for m in marks):
            g = SegGrid(cell=4.0)
            org = orgs[vn]; v = V[vn]
            keys = ["vh", "vo", "vs"] + (["hh", "ho"] if self.hidden(vn) else [])
            for key in keys:
                for pl in v.get(key, []):
                    for i in range(len(pl) - 1):
                        g.add((org[0] + pl[i][0] * k, org[1] + pl[i][1] * k), (org[0] + pl[i + 1][0] * k, org[1] + pl[i + 1][1] * k))
            for (vn2, X, Y, R, lab, e) in marks:
                if vn2 != vn: continue
                g.add((X - e, Y), (X + e, Y)); g.add((X, Y - e), (X, Y + e))
            for P0, P1 in side_axes:
                g.add(P0, P1)
            for d_ in sh.anno()["dims"]:
                if d_.get("view") != vn: continue
                for p_, q_ in d_.get("segs", []) + d_.get("ext", []): g.add(tuple(p_), tuple(q_))
            if vn == "main" and self.c("mode") == "full":
                from . import eskd_fulldim
                for pl in eskd_fulldim.back_contour_lines(self.d, self.views(), self.cfg, k):
                    for i in range(len(pl) - 1):
                        g.add((org[0] + pl[i][0] * k, org[1] + pl[i][1] * k), (org[0] + pl[i + 1][0] * k, org[1] + pl[i + 1][1] * k))
            grids[vn] = g
        placed = []
        bad_labels = []

        cpts = []
        if self.c("mode") == "full" and "main" in orgs:
            o_ = orgs["main"]
            cpts = [(o_[0] + q[0] * k, o_[1] + q[1] * k) for f in (self.d.get("contours") or {}).get("features", [])
                    for s_ in f["segs"] for q in (s_.get("p") or [])]
        for vn, X, Y, R, lab, e in marks:
            w = sh.twidth(lab, 3.5); h = 3.5
            best = None
            for f in (1.0, 1.5, 2.2, 3.0):
                c = (R * 0.72 + 0.9) * f + (f - 1) * 1.0
                cs = c * 1.42
                opts = [(X + c, Y + c), (X - c - w, Y + c), (X + c, Y - c - h), (X - c - w, Y - c - h),
                        (X + cs, Y - h / 2), (X - cs - w, Y - h / 2), (X - w / 2, Y + cs), (X - w / 2, Y - cs - h)]
                for (tx, ty) in opts:
                    box = (tx - 0.3, ty - 0.3, tx + w + 0.3, ty + h + 0.3)
                    bad = 0
                    for vn2, X2, Y2, R2, _, _ in marks:
                        if vn2 != vn: continue
                        qx = min(max(X2, box[0]), box[2]); qy = min(max(Y2, box[1]), box[3])
                        if math.hypot(qx - X2, qy - Y2) < R2 + 0.3: bad += 2
                    for b in placed:
                        if boxes_overlap(box, b): bad += 3
                    if vn == "main":
                        bad += 2 * sum(1 for q in cpts if box[0] - 1.0 <= q[0] <= box[2] + 1.0 and box[1] - 1.0 <= q[1] <= box[3] + 1.0)
                    if best is None or bad < best[0]:
                        bad += grids[vn].hits(box)
                    else:
                        continue
                    if best is None or bad < best[0]: best = (bad, tx, ty, box)
                    if bad == 0: break
                if best[0] == 0: break
            n, tx, ty, box = best
            placed.append(box)
            sh.text(tx, ty, lab, 3.5)
            sh.anno()["boxes"].append(("hole_no", (tx, ty, tx + w, ty + h)))
            sh.anno().setdefault("hole_numbers", []).append({"num": lab, "view": vn, "c": (X, Y), "box": (tx, ty, tx + w, ty + h)})
            if n: bad_labels.append(lab)
        self.report["hole_label_conflicts"] = bad_labels
        if bad_labels:
            self.warn("номера отверстий %s: рядом с отверстием нет места без линий изображения — номер задевает "
                      "линию (ГОСТ 2.307 п. 5.31); нужен выносной элемент или больший масштаб" % ", ".join(bad_labels))

    def _place_hole_shelves(self, sh, groups, marks, V, orgs, k, side_axes=()):
        T = sh.thin()
        grid = {}
        for vn in set(m[0] for m in marks):
            g_ = SegGrid(cell=4.0); org = orgs[vn]
            for key in ["vh", "vo", "vs"] + (["hh", "ho"] if self.hidden(vn) else []):
                for pl in V[vn].get(key, []):
                    for i in range(len(pl) - 1):
                        g_.add((org[0] + pl[i][0] * k, org[1] + pl[i][1] * k), (org[0] + pl[i + 1][0] * k, org[1] + pl[i + 1][1] * k))
            for (vn2, X, Y, R, lab, e) in marks:
                if vn2 == vn: g_.add((X - e, Y), (X + e, Y)); g_.add((X, Y - e), (X, Y + e))
            for P0, P1 in side_axes: g_.add(P0, P1)
            for d_ in sh.anno()["dims"]:
                if d_.get("view") != vn: continue
                for p_, q_ in d_.get("segs", []) + d_.get("ext", []): g_.add(tuple(p_), tuple(q_))
                bx_ = d_["box"]
                for p_, q_ in (((bx_[0], bx_[1]), (bx_[2], bx_[1])), ((bx_[2], bx_[1]), (bx_[2], bx_[3])),
                               ((bx_[2], bx_[3]), (bx_[0], bx_[3])), ((bx_[0], bx_[3]), (bx_[0], bx_[1]))):
                    g_.add(p_, q_)
            grid[vn] = g_
        placed = []; rep_ = []
        by_no = {m[4]: m for m in marks}

        ra_ = self._sheet_marks_apply() and self._ra_form().get("form") == "supply_corner"
        ra_txt, ra_meth = self.c("ra"), self.c("ra_method")
        if ra_ and ra_txt and getattr(self, "star", ""): ra_txt = ra_txt + "*"
        for g in groups:
            if not g["view"] or str(g["nums"][0]) not in by_no: continue
            vn, X, Y, R, lab, e = by_no[str(g["nums"][0])]
            txt = self._shelf_text(g)
            w_t = sh.twidth(txt, 3.5) + 2
            w = w_t + (sh.ra_mark_size(ra_txt, ra_meth)[0] if ra_ else 0)
            best = None
            for ang in (45, 135, 315, 225, 60, 120, 300, 240):
                a = math.radians(ang); ux, uy = math.cos(a), math.sin(a)
                for L in (8.0, 14.0, 22.0):
                    M = (X + ux * R, Y + uy * R); Q = (X + ux * (R + L), Y + uy * (R + L))
                    x0 = Q[0] if ux >= 0 else Q[0] - w
                    sb_ = shelf_base(txt, 3.5)
                    box = (x0 + 1, Q[1] + sb_, x0 + w - 1, Q[1] + max(sb_ + 3.5, 7.0 if ra_ else 0.0))
                    eb = (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)
                    cost = 5 * grid[vn].hits(eb) + sum(1 for (p_, q_) in [((M[0] + ux * 0.5, M[1] + uy * 0.5), Q)]
                                                       if grid[vn].hits((min(p_[0], q_[0]), min(p_[1], q_[1]), max(p_[0], q_[0]), max(p_[1], q_[1]))) > 2)
                    cost += 5 * sum(1 for b_ in placed if boxes_overlap(eb, b_))
                    cost += 3 * sum(1 for (vn2, X2, Y2, R2, _, _) in marks if vn2 == vn and (X2, Y2) != (X, Y)
                                    and box[0] - R2 <= X2 <= box[2] + R2 and box[1] - R2 <= Y2 <= box[3] + R2)
                    cost += 0.05 * L
                    if best is None or cost < best[0]: best = (cost, M, Q, x0, box, ang)
            cost, M, Q, x0, box, ang = best
            sh.line(M[0], M[1], Q[0], Q[1], T); sh.arrow(M[0], M[1], ang + 180)
            sh.line(x0, Q[1], x0 + w, Q[1], T)
            sh.text(box[0], box[1], txt, 3.5)

            sh.anno()["boxes"].append(("hole_shelf", (box[0], box[1], x0 + w_t - 1, box[1] + 3.5) if ra_ else box))
            if ra_:
                kk = 1 / math.tan(math.radians(60))
                sh._sign(x0 + w_t + 1.0 + 3.5 * kk, Q[1], 3.5, ra_txt if ra_meth != "not_processed" else None, ra_meth, T)
                sh.anno()["boxes"].append(("ra", (x0 + w_t, Q[1], x0 + w, Q[1] + 7.0)))
            placed.append(box)
            sh.anno().setdefault("hole_shelves", []).append({"text": txt, "view": vn, "tip": M, "c": (X, Y), "group": g["index"],
                                                             "n": len(g["pts"]),
                                                             "box": (box[0], box[1], x0 + w_t - 1, box[1] + 3.5) if ra_ else box})
            rep_.append({"text": txt, "view": vn, "conflicts": round(cost, 2), "group": g["index"],
                         **({"ra": ra_txt, "method": ra_meth} if ra_ else {})})
        self.report["hole_shelves"] = rep_
        self.report["hole_label_conflicts"] = [r_["text"] for r_ in rep_ if r_["conflicts"] >= 5]

    def _side_axes(self, groups, V, orgs, k):
        out = []
        fr = self.d["frames"]
        mode = self.c("side_axes")
        if not mode: return out
        merged = {}
        for g in groups:
            for (x, y, h, rec) in g["pts"]:
                for vn in V:
                    t = fr[vn][2]
                    if abs(dot(h["a"], t)) > 1e-6: continue
                    a0 = [h["foot"][i] + h["a"][i] * h["tmin"] for i in range(3)]
                    a1 = [h["foot"][i] + h["a"][i] * h["tmax"] for i in range(3)]
                    p0 = self.project_pt(a0, vn); p1 = self.project_pt(a1, vn)
                    P0 = (orgs[vn][0] + p0[0] * k, orgs[vn][1] + p0[1] * k)
                    P1 = (orgs[vn][0] + p1[0] * k, orgs[vn][1] + p1[1] * k)
                    L = math.hypot(P1[0] - P0[0], P1[1] - P0[1])
                    if L < 1e-6: continue
                    ux, uy = (P1[0] - P0[0]) / L, (P1[1] - P0[1]) / L
                    if mode is True or self.hidden(vn) == "all":
                        out.append(((P0[0] - ux * 2.5, P0[1] - uy * 2.5), (P1[0] + ux * 2.5, P1[1] + uy * 2.5)))
                        continue
                    rad = rec["dmax"] / 2
                    band = (p0, p1, rad)
                    drawn = False
                    for key in ("vh", "vo", "hh", "ho"):
                        for pl in V[vn].get(key, []):
                            for i in range(len(pl) - 1):
                                s_ = (pl[i], pl[i + 1])
                                ls = math.hypot(s_[1][0] - s_[0][0], s_[1][1] - s_[0][1])
                                if ls < 0.5 or abs((s_[1][0] - s_[0][0]) * (p1[1] - p0[1]) - (s_[1][1] - s_[0][1]) * (p1[0] - p0[0])) > PAR_SIN * ls * math.hypot(p1[0] - p0[0], p1[1] - p0[1]):
                                    continue
                                if self._in_band(s_, band): drawn = True; break
                            if drawn: break
                        if drawn: break
                    if not drawn: continue

                    if ux < -1e-9 or (abs(ux) <= 1e-9 and uy < 0): ux, uy = -ux, -uy
                    off = -P0[0] * uy + P0[1] * ux
                    s0 = P0[0] * ux + P0[1] * uy; s1 = P1[0] * ux + P1[1] * uy
                    lo, hi = min(s0, s1) - 2.5, max(s0, s1) + 2.5
                    for (vk, dk, ok_), iv in merged.items():
                        if vk == vn and abs(dk[0] - ux) < 1e-6 and abs(dk[1] - uy) < 1e-6 and abs(ok_ - off) < MIN_GAP:
                            for seg in iv:
                                if lo <= seg[1] and seg[0] <= hi:
                                    seg[0] = min(seg[0], lo); seg[1] = max(seg[1], hi); break
                            else:
                                iv.append([lo, hi])
                            break
                    else:
                        merged[(vn, (round(ux, 9), round(uy, 9)), off)] = [[lo, hi]]
        for (vn, (ux, uy), off), iv in merged.items():
            for lo, hi in iv:
                out.append(((lo * ux - off * uy, lo * uy + off * ux), (hi * ux - off * uy, hi * uy + off * ux)))
        return out

    def _draw_bases(self, sh, plan, Vd, orgs, k, secs):
        link = float(self.cfg.get("_debug_base_link", 7.0))
        grid = SegGrid(self._image_segments(Vd, orgs, k, secs) + list(getattr(self, "_marker_segs", [])), cell=4.0)
        dims = sh.anno()["dims"] + sh.anno().get("ordinates", [])
        th = 3.5 * math.sqrt(3) / 2; F = 7.0
        placed = []
        for pb in plan["bases"]:
            vn = pb["view"]; o_ = orgs[vn]
            a = math.radians(pb["ang"]); ux, uy = math.cos(a), math.sin(a)
            cands = []
            if pb.get("segs"):
                ax = pb["axis"]; oo = 1 - ax
                lo = min(min(p_[oo], q_[oo]) for p_, q_ in pb["segs"]); hi = max(max(p_[oo], q_[oo]) for p_, q_ in pb["segs"])

                mg = 4.0 / k
                for f in (0.5, 0.35, 0.65, 0.25, 0.75, 0.15, 0.85, 0.42, 0.58, 0.05, 0.95):
                    tgt = lo + (hi - lo) * f
                    best_ = None
                    for p_, q_ in pb["segs"]:
                        l2, h2 = sorted((p_[oo], q_[oo]))
                        if h2 - l2 < 2 * mg: continue
                        qv = min(max(tgt, l2 + mg), h2 - mg)
                        if best_ is None or abs(qv - tgt) < abs(best_ - tgt): best_ = qv
                    if best_ is None: continue
                    pt = [0.0, 0.0]; pt[ax] = pb["segs"][0][0][ax]; pt[oo] = best_
                    cands.append((tuple(pt), abs(f - 0.5)))

                for end, sgn_ in ((hi, 1), (lo, -1)):
                    for dd in (6.0, 10.0):
                        pt = [0.0, 0.0]; pt[ax] = pb["segs"][0][0][ax]; pt[oo] = end + sgn_ * dd / k
                        cands.append((tuple(pt), 2.0 + dd / 10, end))
                if not cands: cands.append((pb["p"], 0.0))
            else:
                cands.append((pb["p"], 0.0))

            cuts = []
            if pb.get("segs"):
                rv, uv, tv = self.d["frames"][vn]
                for s_ in secs:
                    if s_.get("line_view", "main") != vn: continue
                    pp, nn = s_["data"]["plane"]; d3 = cross(nn, tv)
                    P0 = (dot(pp, rv), dot(pp, uv)); Dd = (dot(d3, rv), dot(d3, uv))
                    ax = pb["axis"]; oo = 1 - ax
                    if abs(Dd[ax]) > 1e-9:
                        tt = (pb["segs"][0][0][ax] - P0[ax]) / Dd[ax]; cuts.append(P0[oo] + tt * Dd[oo])
                if vn == "main" and self.c("mode") == "full":
                    mine = set(x.get("name") for x in (self.c("sections") or []))
                    ax = pb["axis"]; oo = 1 - ax
                    for nm, sd_ in (self.d.get("sections") or {}).items():
                        tr = (sd_.get("trace") or {}).get("main") if isinstance(sd_, dict) else None
                        if nm in mine or not tr: continue
                        P0 = tuple(tr[0]); Dd = (tr[1][0] - tr[0][0], tr[1][1] - tr[0][1])
                        if abs(Dd[ax]) > 1e-9:
                            tt = (pb["segs"][0][0][ax] - P0[ax]) / Dd[ax]; cuts.append(P0[oo] + tt * Dd[oo])
            best = None
            for cd in cands:
                pt, pen = cd[0], cd[1]; ext_end = cd[2] if len(cd) > 2 else None
                X, Y = o_[0] + pt[0] * k, o_[1] + pt[1] * k
                if cuts and any(abs(pt[1 - pb["axis"]] - c_) * k < 14.0 for c_ in cuts): pen += 5
                cx, cy = X + ux * (th + link + F / 2), Y + uy * (th + link + F / 2)
                fr_ = (cx - F / 2, cy - F / 2, cx + F / 2, cy + F / 2)
                eb = (fr_[0] - NUM_CLEAR, fr_[1] - NUM_CLEAR, fr_[2] + NUM_CLEAR, fr_[3] + NUM_CLEAR)
                ln = ((X + ux * th, Y + uy * th), (X + ux * (th + link), Y + uy * (th + link)))
                cost = 5 * grid.hits(eb) + pen
                cost += 5 * sum(1 for d_ in dims if boxes_overlap(eb, d_["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in d_["segs"]))
                cost += 5 * sum(1 for kind, b_ in sh.anno()["boxes"] if boxes_overlap(eb, b_))

                lb = (min(ln[0][0], ln[1][0]) - 0.8, min(ln[0][1], ln[1][1]) - 0.8, max(ln[0][0], ln[1][0]) + 0.8, max(ln[0][1], ln[1][1]) + 0.8)
                cost += 5 * sum(1 for kind, b_ in sh.anno()["boxes"] if kind not in ("base", "base_tri") and boxes_overlap(lb, b_))
                cost += 5 * sum(1 for p_, q_ in getattr(self, "_marker_segs", []) if seg_hits_box(p_, q_, eb) or seg_hits_box(p_, q_, lb))
                cost += 5 * sum(1 for b_ in placed if boxes_overlap(eb, b_))

                for d_ in dims:
                    for p_, q_ in d_.get("ext", []):
                        if abs(ux) > 0.5 and abs(p_[1] - q_[1]) < 1e-6 and abs(p_[1] - Y) < 1.0: cost += 5
                        if abs(uy) > 0.5 and abs(p_[0] - q_[0]) < 1e-6 and abs(p_[0] - X) < 1.0: cost += 5
                if ext_end is not None:
                    E_ = list(pt); E_[1 - pb["axis"]] = ext_end
                    Es = (o_[0] + E_[0] * k, o_[1] + E_[1] * k)
                    cb = (min(Es[0], X) - 0.3, min(Es[1], Y) - 0.3, max(Es[0], X) + 0.3, max(Es[1], Y) + 0.3)
                    cost += 5 * sum(1 for kind, b_ in sh.anno()["boxes"] if boxes_overlap(cb, b_))
                    cost += 5 * sum(1 for d_ in dims if boxes_overlap(cb, d_["box"]))
                else:
                    Es = None
                if best is None or cost < best[0]: best = (cost, X, Y, fr_, Es)
            cost, X, Y, fr_, Es = best
            if Es is not None: sh.line(Es[0], Es[1], X, Y, sh.thin())
            sh.base_symbol(X, Y, pb["ang"], pb["letter"], link=link)
            placed.append(fr_)
            pb["drawn"] = {"tip": (X, Y), "frame": fr_, "conflicts": cost}
        self._draw_marks(sh, plan, orgs, k, grid, dims, placed)

        cnt = getattr(self, "_base_dims_final", {}) or {}
        rep_ = []
        for pb in plan["bases"]:
            c_ = cnt.get((pb.get("main_axis"), KEY(pb["main_val"])), {}) if pb.get("main_val") is not None else {}
            here = c_.get(pb["view"], 0)
            other = max([(n_, v_) for v_, n_ in c_.items() if v_ != pb["view"]] or [(0, None)])
            rep_.append({"letter": pb["letter"], "face": pb.get("face"), "view": pb["view"], "side": pb["side"],
                         "dims_here": here, "best_other": other[1], "dims_other": other[0], "forced": pb.get("forced", False),
                         "conflicts": round(pb.get("drawn", {}).get("conflicts", 0), 2)})
        self.report["bases_placed"] = rep_

    def _check_ra_supply(self, groups):
        marks = [m for m in self.report.get("marks") or [] if m.get("kind") == "ra"]
        shelves = [s_ for s_ in self.report.get("hole_shelves") or [] if s_.get("ra")]
        miss = ["кромки контура %d" % (i + 1) for i in range(len(getattr(self, "_ra_contours", [])))
                if not any(m.get("contour") and m["face"] == "контур %d" % (i + 1) for m in marks)]
        miss += [self._ra_hole_face(g) for g in groups
                 if not any(m.get("group") == g["index"] for m in marks) and not any(s_.get("group") == g["index"] for s_ in shelves)]
        if miss:
            self._geom_errs = getattr(self, "_geom_errs", []) + [
                "шероховатость: в углу «√○ (√)», а на %s нет знака — их шероховатость не нормирована (ГОСТ 2.309-73 п. 2.7, "
                "примечание; пп. 2.8, 2.12); нужен знак на изображении или cfg[\"ra_form\"] = \"removal_corner\"" % ", ".join(miss)]
        self.report.setdefault("ra_form", {})["missing"] = miss

    def _ra_normed(self, tb):
        if self.c("ra_method") != "not_processed": return True
        mat = tb.get("material")
        asm = (mat.get("assortment") if isinstance(mat, dict) else
               (str(mat).split("\n")[0] if mat and "\n" in str(mat) else "")) or ""
        if re.search(r"\b(ГОСТ|ОСТ|ТУ|СТО|DIN|ISO|EN|ASTM)\b", asm):
            return True
        self.report["notes"].append("шероховатость не нормирована: знак √○ без параметра означает состояние по документу "
                                    "на материал (ГОСТ 2.309-73, п. 1.4), а в графе 3 «%s» нет сортамента с документом — "
                                    "требование было бы неопределённым (п. 1.1); вопрос конструктору: параметр Ra или "
                                    "документ на материал" % (" / ".join(str(v) for v in mat.values()) if isinstance(mat, dict)
                                                             else str(mat or "—")).replace("\n", " / "))
        self.report["ra_not_normed"] = True
        return False

    def _derived_by_origin(self, plan):
        out = []
        C = self.d.get("contours") or {}
        slabs = C.get("slabs") or []
        from .eskd_fulldim import loop_points
        loops = []
        for sl in slabs:
            for l in sl["loops"]:
                pl = [tuple(q) for q in loop_points(l["segs"], 6.0)]
                if len(pl) >= 3:
                    xs = [q[0] for q in pl]; ys = [q[1] for q in pl]
                    loops.append(((min(xs), min(ys), max(xs), max(ys)), pl))
        inside = lambda q: any(_in_loops([lp], q) for lp in loops) if loops else True
        bm = self.d["views"]["main"]["bb"]; lv = self._levels()
        ext = [(bm[0], bm[2]), (bm[1], bm[3]), (lv[0], lv[-1]) if lv else (-1e9, 1e9)]
        arcs = {}
        for a_ in self._profile_arcs(): arcs.setdefault(a_["view"], []).append(a_)
        txt_of = lambda q: q["txt"] if "txt" in q else self._level_text(q["L"], q["base"], q["other"])
        on_arc = lambda pt, vn: pt and any(abs(math.hypot(pt[0] - a_["c"][0], pt[1] - a_["c"][1]) - a_["R"]) < 0.02
                                           for a_ in arcs.get(vn, []))

        ch_bad = set((q["chamfer"], q.get("view")) for q in plan.get("fdims", []) if q.get("chamfer") is not None
                     and (on_arc(q.get("pl"), q.get("view")) or on_arc(q.get("pb"), q.get("view"))))
        for q in list(plan.get("fdims", [])) + list(plan.get("chain", [])):
            vn = q.get("view"); why = None
            if q.get("chamfer") is not None:
                if (q["chamfer"], vn) in ch_bad:
                    why = "катет фаски до точки на дуге профиля (пересечение фаски с криволинейной поверхностью)"
            elif q.get("def"):
                ax, anc, v = q["def"]
                if self._model_centre(vn, q.get("pl")):
                    why = None
                elif self._dim_origin.get((vn, ax, KEY(v))):
                    why = self._dim_origin[(vn, ax, KEY(v))]
                elif v < ext[ax][0] - 1e-3 or v > ext[ax][1] + 1e-3:
                    why = "координата за габаритом детали (%s…%s)" % (num(ext[ax][0]), num(ext[ax][1]))
                else:
                    cp = getattr(self, "_centre_pts", {}).get((vn, KEY(q["pl"][0]), KEY(q["pl"][1]))) if q.get("pl") else None
                    if cp is not None and str(vn) in ("main", "rear") and self._img_is_plan(vn):
                        am = _ax_map(self._frames_img.get(vn) if hasattr(self, "_frames_img") and vn in self._frames_img
                                     else self.d["frames"][vn], self.d["frames"]["main"])
                        pm = [0.0, 0.0]
                        for i_ in (0, 1): pm[am[i_][0]] = am[i_][1] * cp[i_]
                        if not inside(tuple(pm)):
                            why = "центр дуги вне материала детали — не обозначается пересечением центровых линий на изображении"
            if why: out.append({"text": txt_of(q), "view": vn, "why": why})
        return out

    def _img_is_plan(self, vn):
        fr = self.d["frames"]
        f = (getattr(self, "_frames_img", {}) or {}).get(vn) or fr.get(vn)
        return bool(f) and abs(abs(dot(f[2], fr["main"][2])) - 1) < 1e-6

    def _dim_tol_entries(self):
        out = []
        for nom, v in (self.c("dim_tol") or {}).items():
            spec = v if isinstance(v, dict) else {"dev": v}
            dev = str(spec.get("dev") or "")
            if not re.fullmatch(r"±\d+(?:,\d+)?", dev):
                raise ContentRuleError("dim_tol: отклонение «%s» размера %s — пишется только симметричное «±…» (ГОСТ 2.307 п. 6.3); "
                                       "несимметричное — верхнее над нижним в два яруса (п. 6.6), генератор его не пишет"
                                       % (dev, nom))
            ax = spec.get("axis")
            out.append({"nom": str(nom), "dev": dev, "axis": "XYZ".index(ax) if ax in ("X", "Y", "Z") else None,
                        "view": spec.get("view")})
        return out

    def _resolve_dim_tol(self, plan):
        self._dim_tol_for, self._dim_tol_errs = {}, []
        ents = self._dim_tol_entries()
        if not ents: return
        qs = [q for q in list(plan.get("dims", [])) + list(plan.get("chain", [])) + list(plan.get("fdims", []))
              if not q.get("ordinate")]
        txt_of = lambda q: q["txt"] if "txt" in q else self._level_text(q["L"], q["base"], q["other"])
        for e in ents:
            hit = [q for q in qs if txt_of(q) == e["nom"] and (e["axis"] is None or (q.get("def") and q["def"][0] == e["axis"]))
                   and (not e["view"] or q.get("view") == e["view"])]
            if not hit:
                self._dim_tol_errs.append("предельное отклонение %s размера %s (cfg dim_tol) — такого размера нет на чертеже: "
                                          "требование потеряно бы (ГОСТ 2.307 п. 6.1: отклонение — после номинала)" % (e["dev"], e["nom"]))
            elif len(hit) > 1:
                self._dim_tol_errs.append("предельное отклонение %s: размеров %s на чертеже %d (%s) — по значению не определено, "
                                          "к какому относится (ГОСТ 2.307 п. 4.6); укажите в dim_tol «axis» (X, Y, Z) и «view»"
                                          % (e["dev"], e["nom"], len(hit), ", ".join(sorted(set("%s %s" % (self._img_name(q["view"]),
                                              AXIS_NAME[q["def"][0]] if q.get("def") else "") for q in hit)))))
            else:
                self._dim_tol_for[id(hit[0])] = e["dev"]

    def _number_text(self, txt, star, q=None):
        dev = getattr(self, "_dim_tol_for", {}).get(id(q)) if q is not None else None
        if dev:
            return star_size(txt + dev, star)
        return star_size(txt, star)

    def _unimaged_ext(self, plan):
        cen = set(getattr(self, "_centres", set())) | set((c_["view"], KEY(c_["b"][0]), KEY(c_["b"][1]))
                                                          for c_ in getattr(self, "_centre_ext", []))

        cen |= set(("main", KEY(r_["seg"]["c"][0]), KEY(r_["seg"]["c"][1])) for el in self._hole_reqs() for r_ in el["reqs"])
        bad = []
        for q in list(plan.get("dims", [])) + list(plan.get("chain", [])) + list(plan.get("fdims", [])):
            vn = q.get("view"); g = self.VG.get(vn) if vn else None
            if g is None or q.get("inside") or q.get("chamfer") is not None: continue
            for key_ in (("p1", "p2") if "p1" in q else ("pl", "pb")):
                pt = q.get(key_)
                if pt is None or (vn, KEY(pt[0]), KEY(pt[1])) in cen: continue
                if not self._on_vis(g, tuple(pt)):
                    bad.append((q.get("txt") or self._level_text(q["L"], q["base"], q["other"]) if "L" in q else q.get("txt"),
                                vn, tuple(round(x, 2) for x in pt)))
        self.report["unimaged_ext"] = bad
        return ["выносная линия размера %s на изображении «%s» начинается в точке %s, где изображение не показывает "
                "элемента (ГОСТ 2.307 п. 5.14: от линии видимого контура) — ошибка сборки чертежа"
                % (t_, self._img_name(v_) if not str(v_).startswith("sec:") else v_[4:], p_) for t_, v_, p_ in bad]

    def _dim_tol_errors(self):
        return list(getattr(self, "_dim_tol_errs", []))

    def _mark_box(self, mk, X, Y, ux, uy, link):
        W, H = mk["wh"]; ex, ey = X + ux * link, Y + uy * link
        if mk["kind"] == "tol":
            if abs(uy) >= abs(ux): return (ex - W / 2, ey if uy > 0 else ey - H, ex + W / 2, (ey + H) if uy > 0 else ey)
            return (ex if ux > 0 else ex - W, ey - H / 2, (ex + W) if ux > 0 else ex, ey + H / 2)
        x0 = ex if ux >= -1e-9 else ex - W
        return (x0, ey, x0 + W, ey + H)

    def _draw_marks(self, sh, plan, orgs, k, grid, dims, placed):
        rep_ = []
        for pb in plan.get("marks", []):
            mk = pb["mark"]; vn = pb["view"]; o_ = orgs[vn]
            link = 7.0
            cands = []
            if pb.get("hole"):
                (cx_, cy_), r_ = pb["hole"]
                for i_, ang_ in enumerate((45, 135, 315, 225, 60, 120, 300, 240)):
                    a_ = math.radians(ang_)
                    cands.append(((cx_ + r_ * math.cos(a_), cy_ + r_ * math.sin(a_)), 0.1 * i_, ang_))
            elif pb.get("segs"):
                ax = pb["axis"]; oo = 1 - ax
                mg = 3.0 / k
                for f in (0.5, 0.35, 0.65, 0.25, 0.75, 0.15, 0.85, 0.42, 0.58, 0.08, 0.92):
                    lo = min(min(p_[oo], q_[oo]) for p_, q_ in pb["segs"]); hi = max(max(p_[oo], q_[oo]) for p_, q_ in pb["segs"])
                    tgt = lo + (hi - lo) * f; best_ = None
                    for p_, q_ in pb["segs"]:
                        l2, h2 = sorted((p_[oo], q_[oo]))
                        if h2 - l2 < 2 * mg: continue
                        qv = min(max(tgt, l2 + mg), h2 - mg)
                        if best_ is None or abs(qv - tgt) < abs(best_ - tgt): best_ = qv
                    if best_ is None: continue
                    pt = [0.0, 0.0]; pt[ax] = pb["segs"][0][0][ax]; pt[oo] = best_
                    cands.append((tuple(pt), abs(f - 0.5), pb["ang"]))
            if not cands: cands.append((pb["p"], 0.0, pb["ang"]))
            best = None
            for pt, pen, ang_ in cands:
                a = math.radians(ang_); ux, uy = math.cos(a), math.sin(a)
                for ln_ in (link, link + 6.0, link + 12.0):
                    X, Y = o_[0] + pt[0] * k, o_[1] + pt[1] * k
                    bx = self._mark_box(mk, X, Y, ux, uy, ln_)
                    eb = (bx[0] - NUM_CLEAR, bx[1] - NUM_CLEAR, bx[2] + NUM_CLEAR, bx[3] + NUM_CLEAR)
                    lead = ((X + ux * 0.5, Y + uy * 0.5), (X + ux * ln_, Y + uy * ln_))
                    cost = 5 * grid.hits(eb) + pen + (ln_ - link) / 6.0
                    cost += 5 * sum(1 for d_ in dims if boxes_overlap(eb, d_["box"]) or any(seg_hits_box(p_, q_, eb) for p_, q_ in d_["segs"]))
                    cost += 5 * sum(1 for d_ in dims if seg_hits_box(lead[0], lead[1], d_["box"]))
                    cost += 5 * sum(1 for kind, b_ in sh.anno()["boxes"] if boxes_overlap(eb, b_) or seg_hits_box(lead[0], lead[1], b_))
                    cost += 5 * sum(1 for p_, q_ in getattr(self, "_marker_segs", []) if seg_hits_box(p_, q_, eb))
                    cost += 5 * sum(1 for b_ in placed if boxes_overlap(eb, b_) or seg_hits_box(lead[0], lead[1], b_))
                    if best is None or cost < best[0]: best = (cost, X, Y, bx, ln_, ang_)
            cost, X, Y, bx, ln_, ang_ = best
            a = math.radians(ang_); ux, uy = math.cos(a), math.sin(a)
            branches = 0
            if mk["kind"] == "tol":
                sh.tol_frame(X, Y, ang_, mk["cells"], link=ln_)
                if "CZ" in mk["cells"]:
                    branches = self._cz_branches(sh, pb, o_, k, X, Y, ux, uy, ln_)
            else:
                sh.ra_mark(X, Y, ang_, mk.get("txt"), mk.get("method", "none"), link=ln_, star=bool(getattr(self, "star", "")),
                           contour=bool(mk.get("contour")))
            placed.append(bx)
            rep_.append({"kind": mk["kind"], "face": mk["face"], "view": vn, "conflicts": round(cost, 2),
                         **({"cells": mk["cells"], "elements": 1 + branches} if mk["kind"] == "tol" else {"ra": mk.get("txt"), "method": mk.get("method")}),
                         **({"contour": True} if mk.get("contour") else {}), **({"group": mk["group"]} if mk.get("group") else {})})
            if mk["kind"] == "tol" and "CZ" in mk["cells"] and 1 + branches < self._face_pieces(mk["face"]):
                self._geom_errs = getattr(self, "_geom_errs", []) + [
                    "допуск «%s» с CZ грани «%s»: соединительная линия подведена к %d элементам из %d — остальные на виде «%s» не "
                    "видны раздельно (ГОСТ Р 2.308-2023 п. 5.10, рис. 13: линия к каждому элементу общего поля)"
                    % (" ".join(mk["cells"][1:]), mk["face"], 1 + branches, self._face_pieces(mk["face"]), self._img_name(vn))]
        if rep_: self.report["marks"] = rep_

    def _cz_branches(self, sh, pb, o_, k, X, Y, ux, uy, ln_):
        if not pb.get("segs"): return 0
        ax = pb["axis"]; oo = 1 - ax
        val = pb["segs"][0][0][ax]
        ivs = sorted(tuple(sorted((p_[oo], q_[oo]))) for p_, q_ in pb["segs"])
        grp = []
        for lo, hi in ivs:
            if grp and lo <= grp[-1][1] + 0.05: grp[-1][1] = max(grp[-1][1], hi)
            else: grp.append([lo, hi])
        here = ((X - o_[0]) / k, (Y - o_[1]) / k)[oo]
        T = sh.thin(); n = 0
        E = (X + ux * ln_, Y + uy * ln_)
        for lo, hi in grp:
            if lo - 1e-6 <= here <= hi + 1e-6 or hi - lo < 1e-3: continue
            pt = [0.0, 0.0]; pt[ax] = val; pt[oo] = (lo + hi) / 2
            PX, PY = o_[0] + pt[0] * k, o_[1] + pt[1] * k
            B = (PX + ux * ln_, PY + uy * ln_)
            sh.line(E[0], E[1], B[0], B[1], T); sh.line(B[0], B[1], PX, PY, T)
            sh.arrow(PX, PY, math.degrees(math.atan2(uy, ux)) + 180)
            sh.anno().setdefault("tol_branches", []).append(((E, B), (B, (PX, PY))))
            n += 1
        return n

    def _axis_letters(self, vn):
        fr = self.d["frames"]
        am = _ax_map(fr[vn], fr["main"]) if vn in fr and "main" in fr else [None, None]
        out = ["XYZ"[am[av][0]] if am[av] is not None else "XY"[av] for av in (0, 1)]
        return tuple(out) if out[0] != out[1] else ("X", "Y")

    def _coord_marker(self, sh, vn, v, org, k, sx=1, sy=1):
        T = sh.thin()
        bb = v["bb"]; g = self.VG[vn]
        bx, by = (bb[0] if sx > 0 else bb[2]), (bb[1] if sy > 0 else bb[3])
        X0, Y0 = org[0] + bx * k, org[1] + by * k
        pl = g.ext_point(0, bx, sy < 0); pb = g.ext_point(1, by, sx < 0)
        ly = (org[1] + pl[1] * k) if pl else Y0
        lx = (org[0] + pb[0] * k) if pb else X0
        sh.line(X0, ly, X0, Y0 - 7 * sy, T)
        sh.line(lx, Y0, X0 - 7 * sx, Y0, T)
        sh.circle(X0, Y0 - 7 * sy, 0.5, T, fill=0); sh.circle(X0 - 7 * sx, Y0, 0.5, T, fill=0)
        sh.line(X0, Y0 - 7 * sy, X0 + 12 * sx, Y0 - 7 * sy, T); sh.arrow(X0 + 12 * sx, Y0 - 7 * sy, 0 if sx > 0 else 180)
        sh.line(X0 - 7 * sx, Y0, X0 - 7 * sx, Y0 + 12 * sy, T); sh.arrow(X0 - 7 * sx, Y0 + 12 * sy, 90 if sy > 0 else 270)
        LX, LY = self._axis_letters(vn)
        wx, wy = sh.twidth(LX, 3.5), sh.twidth(LY, 3.5)
        tx = (X0 + 13, Y0 - 7 * sy - 1.75) if sx > 0 else (X0 - 13 - wx, Y0 - 7 * sy - 1.75)
        ty = (X0 - 7 * sx - wy / 2, Y0 + 13 if sy > 0 else Y0 - 13 - 3.5)
        sh.text(tx[0], tx[1], LX, 3.5)
        sh.text(ty[0], ty[1], LY, 3.5)
        ms = getattr(self, "_marker_segs", None)
        if ms is not None:
            ms += [((X0, ly), (X0, Y0 - 7 * sy)), ((lx, Y0), (X0 - 7 * sx, Y0)), ((X0, Y0 - 7 * sy), (X0 + 12 * sx, Y0 - 7 * sy)),
                   ((X0 - 7 * sx, Y0), (X0 - 7 * sx, Y0 + 12 * sy))]
            sh.anno()["boxes"].append(("axis_X", (tx[0], tx[1], tx[0] + wx, tx[1] + 3.5)))
            sh.anno()["boxes"].append(("axis_Y", (ty[0], ty[1], ty[0] + wy, ty[1] + 3.5)))

        sh.anno().setdefault("coord_markers", []).append({"view": vn, "origin": (X0, Y0), "sx": sx, "sy": sy,
                                                          "letters": (LX, LY)})


PACK_RES = 1.0
NO_FIT = "не помещаются ни на одном формате"
EXP_GAP = 6.0


class OccGrid:
    def __init__(self, field, res=PACK_RES):
        self.x0, self.y0, x1, y1 = field
        self.res = res
        self.nx = max(0, int(math.floor((x1 - self.x0) / res + 1e-9)))
        self.ny = max(0, int(math.floor((y1 - self.y0) / res + 1e-9)))
        self.b = np.zeros((self.ny, self.nx), dtype=np.int32)
        self._I = None

    def copy(self):
        o = OccGrid.__new__(OccGrid)
        o.x0, o.y0, o.res, o.nx, o.ny = self.x0, self.y0, self.res, self.nx, self.ny
        o.b = self.b.copy(); o._I = None
        return o

    def block(self, r, pad=0.0):
        i0 = max(0, int(math.floor((r[0] - pad - self.x0) / self.res + 1e-9)))
        j0 = max(0, int(math.floor((r[1] - pad - self.y0) / self.res + 1e-9)))
        i1 = min(self.nx, int(math.ceil((r[2] + pad - self.x0) / self.res - 1e-9)))
        j1 = min(self.ny, int(math.ceil((r[3] + pad - self.y0) / self.res - 1e-9)))
        if i1 > i0 and j1 > j0:
            self.b[j0:j1, i0:i1] = 1
            self._I = None

    def free_map(self, ww, hh):
        if ww > self.nx or hh > self.ny:
            return None
        if self._I is None:
            I = np.zeros((self.ny + 1, self.nx + 1), dtype=np.int64)
            I[1:, 1:] = self.b.cumsum(0).cumsum(1)
            self._I = I
        I = self._I
        ny, nx = self.ny - hh + 1, self.nx - ww + 1
        return (I[hh:hh + ny, ww:ww + nx] - I[0:ny, ww:ww + nx] - I[hh:hh + ny, 0:nx] + I[0:ny, 0:nx]) == 0


def _cells(r, res):
    a = int(math.floor(r[0] / res + 1e-9)); b = int(math.floor(r[1] / res + 1e-9))
    return a, b, max(1, int(math.ceil(r[2] / res - 1e-9)) - a), max(1, int(math.ceil(r[3] / res - 1e-9)) - b)


def body_map(parts):
    res = parts[0][0].res
    cs = [(g, _cells(r, res)) for g, r in parts]
    W = max(a + w for g, (a, b, w, h) in cs); H = max(b + h for g, (a, b, w, h) in cs)
    g0 = parts[0][0]
    if W > g0.nx or H > g0.ny:
        return None
    M = np.ones((g0.ny - H + 1, g0.nx - W + 1), dtype=bool)
    for g, (a, b, w, h) in cs:
        F = g.free_map(w, h)
        if F is None:
            return None
        M &= F[b:b + M.shape[0], a:a + M.shape[1]]
    return M


def _shr(r, dx, dy):
    return (r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)


def _ext_of(rects):
    return (min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))


def _nearest(M, x0, y0, res, tx, ty):
    jj, ii = np.nonzero(M)
    k = int(np.argmin((x0 + ii * res - tx) ** 2 + (y0 + jj * res - ty) ** 2))
    return int(ii[k]), int(jj[k])


def place_body(field, obstacles, rects, target, fixed=None):
    base = OccGrid(field)
    for o in obstacles:
        base.block(o)
    ce = _ext_of(rects)
    M = body_map([(base, _shr(r, -ce[0], -ce[1])) for r in rects])
    if M is None or not M.any():
        return None
    if fixed is not None:
        i = int(math.floor((ce[0] + fixed[0] - base.x0) / base.res + 1e-9))
        j = int(math.floor((ce[1] + fixed[1] - base.y0) / base.res + 1e-9))
        return fixed if 0 <= j < M.shape[0] and 0 <= i < M.shape[1] and M[j, i] else None
    a, b = _nearest(M, base.x0, base.y0, base.res, target[0] - (ce[2] - ce[0]) / 2, target[1] - (ce[3] - ce[1]) / 2)
    return (base.x0 + a * base.res - ce[0], base.y0 + b * base.res - ce[1])


def pack_images(field, obstacles, group, items, gap, target, tries=12):
    base = OccGrid(field)
    for o in obstacles:
        base.block(o)
    res = base.res
    ge = _ext_of([e for _n, _r, e in group])
    G = body_map([(base, _shr(e, -ge[0], -ge[1])) for _n, _r, e in group])
    if G is None or not G.any():
        return None
    jj, ii = np.nonzero(G)
    order = [_nearest(G, base.x0, base.y0, res, target[0] - (ge[2] - ge[0]) / 2, target[1] - (ge[3] - ge[1]) / 2)]
    for key in (ii - jj, ii + jj, -ii - jj, -ii + jj):
        k = int(np.argmin(key)); order.append((int(ii[k]), int(jj[k])))
    step = max(1, len(ii) // max(1, tries))
    order += [(int(a), int(b)) for a, b in zip(ii[::step], jj[::step])]
    area = lambda it: -(it[2][2] - it[2][0]) * (it[2][3] - it[2][1])
    orders = [list(items)]
    for key in (area, lambda it: -(it[2][3] - it[2][1])):
        o = sorted(items, key=key)
        if o not in orders:
            orders.append(o)
    seen = set()
    for (i, j), its in ((p_, o_) for p_ in order for o_ in orders):
        if (i, j, id(its)) in seen:
            continue
        seen.add((i, j, id(its)))
        if len(seen) > (tries + 5) * len(orders):
            break
        d0 = (base.x0 + i * res - ge[0], base.y0 + j * res - ge[1])
        occE, occR = base.copy(), OccGrid(field, res)
        placed, exps = {}, []
        for n, r, e in group:
            placed[n] = d0
            occE.block(_shr(e, *d0), EXP_GAP); occR.block(_shr(r, *d0), gap); exps.append(_shr(e, *d0))
        ok = True
        for n, r, e in its:
            M = body_map([(occE, _shr(e, -e[0], -e[1])), (occR, _shr(r, -e[0], -e[1]))])
            if M is None or not M.any():
                ok = False
                break
            ce = _ext_of(exps)
            w, h = e[2] - e[0], e[3] - e[1]
            mj, mi = np.nonzero(M)
            X0 = occE.x0 + mi * res; Y0 = occE.y0 + mj * res
            dx = np.maximum(0, np.maximum(ce[0] - (X0 + w), X0 - ce[2]))
            dy = np.maximum(0, np.maximum(ce[1] - (Y0 + h), Y0 - ce[3]))
            cc = (X0 + w / 2 - (ce[0] + ce[2]) / 2) ** 2 + (Y0 + h / 2 - (ce[1] + ce[3]) / 2) ** 2
            k = int(np.argmin(np.hypot(dx, dy) * 1000 + np.sqrt(cc)))
            d = (float(X0[k]) - e[0], float(Y0[k]) - e[1])
            placed[n] = d
            occE.block(_shr(e, *d), EXP_GAP); occR.block(_shr(r, *d), gap); exps.append(_shr(e, *d))
        if not ok:
            continue
        s = place_body(field, obstacles, exps, target) or (0.0, 0.0)
        return {n: (d[0] + s[0], d[1] + s[1]) for n, d in placed.items()}
    return None


class _ProbeSheet:
    def twidth(self, s, size=3.5):
        from .eskd_pdf import _Probe
        return _Probe().twidth(s, size)

    def thin(self): return S2

    def anno(self): return {"dims": [], "leaders": [], "boxes": []}


class AssemblyDrawing:
    def __init__(self, data, positions, cfg):
        self.d = data; self.pos = positions; self.cfg = cfg
        self.report = {"warnings": [], "notes": []}
        self._others = {}

    def warn(self, s):
        if s not in self.report["warnings"]: self.report["warnings"].append(s)

    def _frame(self, vn):
        return self.d["frames"][vn]

    def proj(self, p, vn):
        r, u, t = self._frame(vn)
        return dot(p, r), dot(p, u), dot(p, t)

    def _pbox(self, it, vn):
        bb = it["bb"]
        pr = [self.proj((a, b, c), vn) for a in (bb[0], bb[3]) for b in (bb[1], bb[4]) for c in (bb[2], bb[5])]
        return (min(p[0] for p in pr), min(p[1] for p in pr), max(p[0] for p in pr), max(p[1] for p in pr),
                min(p[2] for p in pr), max(p[2] for p in pr))

    PROBE_F = (0.5, 0.3, 0.7, 0.15, 0.85)

    def _probe_cands(self, it, vn):
        x0, y0, x1, y1, z0, z1 = self._pbox(it, vn)
        cx, cy, cz = self.proj(it["c"], vn)
        cands = [(cx, cy)]
        for fx in self.PROBE_F:
            for fy in self.PROBE_F:
                cands.append((x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy))
        return cands

    def probe_points(self):
        byleaf = {}
        for i, it in enumerate(self.d["items"]): byleaf.setdefault(it["leaf"], []).append(i)
        out = {}
        for P in self.pos:
            for lf_ in (P["leaf"] if isinstance(P["leaf"], list) else [P["leaf"]]):
                for i in byleaf.get(lf_, []):
                    it = self.d["items"][i]
                    if it.get("proj"): continue
                    out[str(i)] = {vn: [[round(x, 4), round(y, 4)] for x, y in self._probe_cands(it, vn)]
                                   for vn in self.LC_VIEWS if vn in self.d.get("frames", {})}
        return out

    def _lc_sig_ok(self):
        sig = self.cfg.get("local_cut_inputs")
        lc = self.d.get("local_cuts") or {}
        if sig is None or not lc: return None
        return lc.get("inputs") == sig

    def _on_image(self):
        if "_oi" not in self.__dict__:
            lc = self.d.get("local_cuts") or {}
            self._oi = (lc.get("on_image") or {}) if self._lc_sig_ok() is not False else {}
        return self._oi

    def _visible_point(self, it, vn, every=False):
        pj = (it.get("proj") or {}).get(vn)
        x0, y0, x1, y1, z0, z1 = self._pbox(it, vn)
        area = (x1 - x0) * (y1 - y0)
        cx, cy, cz = self.proj(it["c"], vn)
        cands = self._probe_cands(it, vn)
        others = self._others.get(vn)
        if others is None:
            others = self._others[vn] = [(o, self._pbox(o, vn)) for o in self.d["items"]]
        plan = self.__dict__.get("_vis_plan")
        ii = self._index().get(id(it))
        oi = None if (pj or plan) else (self._on_image().get(str(ii)) or {}).get(vn)
        away = [] if plan else [(R, aff) for R, aff, _va in (self.__dict__.get("_cut_away") or {}).get(vn, ())]
        proof = "proj" if pj else ("fc" if oi is not None else "bbox")
        cut_pts = []
        if not plan:
            for R, aff, va in (self.__dict__.get("_cut_away") or {}).get(vn, ()):
                for x, y, *_z in va.get(str(ii), ()):
                    if R.contains((x, y)) and (x, y) not in cut_pts: cut_pts.append((x, y))
        for q in cut_pts:
            self._proof[(ii, vn, q)] = "cut"
        if not every and proof == "bbox" and cut_pts:
            return True, cut_pts[0], area
        found = []
        for j, (x, y) in enumerate(cands):
            if pj and not _inside(pj["poly"], (x, y)): continue
            if oi is not None and not (j < len(oi) and oi[j]): continue
            if any(ii in aff and R.contains((x, y)) for R, aff in away): continue
            hid = False
            for o, ob in others:
                if o is it or o["vol"] <= it["vol"] * 0.05: continue
                op = (o.get("proj") or {}).get(vn)
                if op:
                    if op["z"] > (pj["z"] if pj else cz) + 0.5 and _inside(op["poly"], (x, y)): hid = True; break
                elif ob[0] < x < ob[2] and ob[1] < y < ob[3] and ob[4] > cz + 0.5:
                    hid = True; break
            if not hid:
                self._proof[(ii, vn, (x, y))] = proof
                if not every: return True, (x, y), area
                if (x, y) not in found: found.append((x, y))
        if every:
            if proof == "bbox":
                return cut_pts if cut_pts else found[:1]
            return found + [q for q in cut_pts if q not in found]
        if cut_pts:
            return True, cut_pts[0], area
        return False, (cx, cy), area

    def _index(self):
        if "_idx" not in self.__dict__:
            self._idx = {id(it): i for i, it in enumerate(self.d["items"])}
        return self._idx

    @property
    def _proof(self):
        return self.__dict__.setdefault("_proof_d", {})

    def _visible(self, it, vn):
        self._others = getattr(self, "_others", {})
        v, p, a = self._visible_point(it, vn)
        return v, a

    LC_GAP = 10.0
    LC_MARGIN = 8.0
    LC_WAVE_CLEAR = 0.5
    LC_SIDE_STEPS = 40
    LC_K_DEFAULT = 0.4
    LC_VIEWS = ("main", "below", "left")

    def _hidden_positions(self):
        self._others = getattr(self, "_others", {})
        byleaf = {}
        for it in self.d["items"]: byleaf.setdefault(it["leaf"], []).append(it)
        out = []
        self._vis_plan = True
        try:
            for P in self.pos:
                cands = self._pos_items(P, byleaf)
                if cands and not any(self._visible_point(it, vn)[0] for vn in self.LC_VIEWS for it in cands):
                    out.append((P, cands))
        finally:
            self._vis_plan = False
        return out

    def _pos_items(self, P, byleaf=None):
        if byleaf is None:
            byleaf = {}
            for it in self.d["items"]: byleaf.setdefault(it["leaf"], []).append(it)
        leaves = P["leaf"] if isinstance(P["leaf"], list) else [P["leaf"]]
        cands = [it for lf_ in leaves for it in byleaf.get(lf_, [])]
        if P.get("sub"):
            cands = [c for c in cands if c["sub"].startswith(P["sub"])] or cands
        return cands

    def _view_axis_segs(self, vn):
        cache = self.__dict__.setdefault("_axis_segs", {})
        if vn not in cache:
            ver, hor = [], []
            v = self.d["views"][vn]
            for pl in list(v.get("vh", [])) + list(v.get("vo", [])):
                for a, b in zip(pl, pl[1:]):
                    dx, dy = b[0] - a[0], b[1] - a[1]
                    L = math.hypot(dx, dy)
                    if L < 1.0: continue
                    if abs(dx) < 0.02 * L: ver.append(((a[0] + b[0]) / 2, min(a[1], b[1]), max(a[1], b[1])))
                    elif abs(dy) < 0.02 * L: hor.append(((a[1] + b[1]) / 2, min(a[0], b[0]), max(a[0], b[0])))
            cache[vn] = (ver, hor)
        return cache[vn]

    def _k_plan(self):
        sc = self.cfg.get("scale")
        if sc: return sc[0] / sc[1], "cfg.scale"
        if self.cfg.get("local_cut_k"): return float(self.cfg["local_cut_k"]), "localcut.py"
        k = (self.d.get("local_cuts") or {}).get("k_plan")
        if k: return float(k), "local_cuts.k_plan"
        return self.LC_K_DEFAULT, "по умолчанию"

    def _wave_band(self, k):
        return _lc.WAVE_INSET / k, (2 * _lc.WAVE_AMP + _lc.WAVE_INSET) / k

    def _item_axis_segs(self, vn, plane=None):
        cache = self.__dict__.setdefault("_item_segs", {})
        key = (vn, None if plane is None else round(plane, 3))
        if key not in cache:
            ver, hor = [], []
            for it in self.d["items"]:
                x0, y0, x1, y1, z0, z1 = self._pbox(it, vn)
                if plane is not None and not (z0 < plane < z1): continue
                if x1 - x0 >= 1.0:
                    hor += [(y0, x0, x1), (y1, x0, x1)]
                if y1 - y0 >= 1.0:
                    ver += [(x0, y0, y1), (x1, y0, y1)]
            cache[key] = (ver, hor)
        return cache[key]

    def _seen_lines(self, vn):
        seen = self.cfg.get("local_cut_lines")
        if seen is None:
            seen = (self.d.get("local_cuts") or {}).get("lines_seen") or {}
        rec = seen.get(vn) or {}
        return ([tuple(s) for s in rec.get("ver", [])], [tuple(s) for s in rec.get("hor", [])])

    @staticmethod
    def _segs_of_lines(pls):
        ver, hor = [], []
        for pl in pls:
            for a, b in zip(pl, pl[1:]):
                dx, dy = b[0] - a[0], b[1] - a[1]
                L = math.hypot(dx, dy)
                if L < 1.0: continue
                if abs(dx) < 0.02 * L: ver.append(((a[0] + b[0]) / 2, min(a[1], b[1]), max(a[1], b[1])))
                elif abs(dy) < 0.02 * L: hor.append(((a[1] + b[1]) / 2, min(a[0], b[0]), max(a[0], b[0])))
        return ver, hor

    def wave_clash(self, vn, r, k, extra=None, plane=None, amp=None, W=None, zone=None):
        ver, hor = self._view_axis_segs(vn)
        sv, sh_ = self._seen_lines(vn)
        ver, hor = ver + sv, hor + sh_
        if extra:
            ver, hor = ver + extra[0], hor + extra[1]
        if W is None:
            W = _lc.wavy_polygon(r, k, amp or _lc.WAVE_AMP)
        out = []
        for axis, c, (x, y) in _lc.wave_conflicts(W, ver, hor, k, zone=zone):
            dist = [abs(x - r[0]), abs(y - r[1]), abs(x - r[2]), abs(y - r[3])]
            out.append((min(range(4), key=lambda i: dist[i]), c))
        return out

    def _cut_region(self, vn, box, rec=None, plane=None):
        w, h = box[2] - box[0], box[3] - box[1]
        m = max(self.LC_MARGIN, 0.2 * max(w, h))
        base = [box[0] - m, box[1] - m, box[2] + m, box[3] + m]
        k, _src = self._k_plan()
        vb = self.d["views"][vn]["bb"]
        best = None

        fit = 0.9 * (min(base[2] - base[0], base[3] - base[1]) * k - 2 * _lc.WAVE_INSET) / 3
        amps = [a_ for a_ in _lc.WAVE_AMPS if a_ <= fit] or [round(max(fit, 0.1), 3)]
        for amp in amps:
            if not _lc.wavy_polygon(base, k, amp):
                continue
            far = (2 * amp + _lc.WAVE_INSET) / k
            d = _lc.LINE_GAP / k
            r = list(base)
            for i, sg in ((0, -1), (1, -1), (2, 1), (3, 1)) * 2:
                r0 = r[i]
                room = max(0.0, (r0 - box[i]) * sg - far - d)
                steps = [0.0]
                for n_ in range(1, 2 * self.LC_SIDE_STEPS + 1):
                    if n_ / 2.0 <= room: steps.append(-n_ / 2.0)
                    steps.append(n_ / 2.0)
                pick = None
                for n_ in steps:
                    r[i] = r0 + sg * float(n_)
                    if i in (0, 2):
                        zone = (r[i] - far - d, r[1] - d, r[i] + far + d, r[3] + d)
                    else:
                        zone = (r[0] - d, r[i] - far - d, r[2] + d, r[i] + far + d)

                    hits = self.wave_clash(vn, r, k, amp=amp, zone=zone)
                    cost = len(hits) + 0.01 * abs(n_)
                    if pick is None or cost < pick[0] - 1e-9:
                        pick = (cost, r[i])
                    if not hits:
                        break
                r[i] = pick[1]

            for i, sg in ((0, -1), (1, -1), (2, 1), (3, 1)):
                if (r[i] - vb[i]) * sg > -m: r[i] = vb[i] + sg * m
            left = self.wave_clash(vn, r, k, amp=amp)
            if best is None or len(left) < len(best[2]):
                best = ([round(v, 3) for v in r], amp, left)
            if not left:
                break
        if best is None:
            return [round(v, 3) for v in base], amps[-1]
        r, amp, left = best
        if left and rec is not None:
            rec.setdefault("region_clash", []).append({"view": vn, "region": r, "wave_amp": amp,
                                                       "sides": sorted(set(left))})
        return r, amp

    def _wave_amp_for(self, vn, r, k):
        for amp in _lc.WAVE_AMPS:
            if _lc.wavy_polygon(r, k, amp) and not self.wave_clash(vn, r, k, amp=amp):
                return amp
        return _lc.WAVE_AMP

    def local_cut_candidates(self):
        if "_lc_cands" in self.__dict__: return self._lc_cands
        spec = self.cfg.get("local_cuts", "auto")
        items = self.d["items"]
        idx = self._index()
        k_plan, k_src = self._k_plan()
        plan = {"spec": spec if isinstance(spec, str) else "list", "hidden": [], "candidates": [],
                "k_plan": round(k_plan, 6), "k_plan_source": k_src}
        out = []
        if spec == "none":
            self._lc_cands = out; self.report["local_cut_plan"] = plan; self._lc_plan_rec = plan
            return out
        hidden = self._hidden_positions()
        plan["hidden"] = [P["pos"] for P, _c in hidden]
        pos_of = {}
        for P, cands in hidden:
            for it in cands: pos_of.setdefault(idx[id(it)], []).append(P["pos"])

        def make(vn, tg, plane=None, region=None):
            boxes = {i: self._pbox(items[i], vn) for i in tg}
            ub = (min(b[0] for b in boxes.values()), min(b[1] for b in boxes.values()),
                  max(b[2] for b in boxes.values()), max(b[3] for b in boxes.values()))
            big = max(tg, key=lambda i: (items[i]["vol"], -i))
            if plane is None:
                plane = round((boxes[big][4] + boxes[big][5]) / 2, 3)
            if region:
                region = list(region); amp = self._wave_amp_for(vn, region, k_plan)
            else:
                region, amp = self._cut_region(vn, ub, plan, plane)
            from .localcut import cut_key
            P_ = {}
            for i in sorted(tg):
                for p_ in pos_of.get(i, ()): P_.setdefault(p_, []).append(i)
            wavy = [[round(x, 3), round(y, 3)] for x, y in _lc.wavy_polygon(region, k_plan, amp)]
            return {"key": cut_key(vn, tg, plane, region), "view": vn, "plane": plane, "region": region,
                    "wavy": wavy, "wave_amp": amp, "targets": sorted(tg),
                    "target_boxes": {str(i): [round(v, 3) for v in boxes[i][:4]] for i in tg}, "positions": P_}

        def depth_groups(vn, grp):
            boxes = {i: self._pbox(items[i], vn) for i in grp}
            rest, out_ = sorted(grp), []
            while rest:
                big = max(rest, key=lambda i: (items[i]["vol"], -i))
                d = (boxes[big][4] + boxes[big][5]) / 2
                g = [i for i in rest if boxes[i][4] - 1e-6 <= d <= boxes[i][5] + 1e-6]
                out_.append(g)
                rest = [i for i in rest if i not in g]
            return out_

        def clusters(vn, tg):
            tg = sorted(tg)
            boxes = {i: self._pbox(items[i], vn) for i in tg}
            parent = {i: i for i in tg}

            def f(i):
                while parent[i] != i: i = parent[i]
                return i
            g = self.LC_GAP
            for a in tg:
                for b in tg:
                    if a < b:
                        A, B = boxes[a], boxes[b]
                        if (A[0] - g < B[2] and B[0] - g < A[2] and A[1] - g < B[3] and B[1] - g < A[3]
                                and A[4] < B[5] and B[4] < A[5]):
                            parent[f(a)] = f(b)
            grp = {}
            for i in tg: grp.setdefault(f(i), []).append(i)
            return sorted(g_ for gr in grp.values() for g_ in depth_groups(vn, gr))

        if isinstance(spec, list):
            for j, e in enumerate(spec):
                vn = e.get("view")
                lv = set(e.get("items") or [])
                tg = [i for i, it in enumerate(items) if it["leaf"] in lv]
                if e.get("region"):
                    rg = e["region"]
                    tg = [i for i in tg if self._pbox(items[i], vn)[0] < rg[2] and self._pbox(items[i], vn)[2] > rg[0]
                          and self._pbox(items[i], vn)[1] < rg[3] and self._pbox(items[i], vn)[3] > rg[1]]
                if not tg:
                    plan.setdefault("warnings", []).append("местный разрез local_cuts[%d] (вид %s): %s — разрез не строится" % (
                        j, vn, "в области %s нет экземпляров изделий %s" % (e.get("region"), ", ".join(sorted(lv)))
                        if e.get("region") else "изделий %s нет в экспорте" % ", ".join(sorted(lv))))
                    plan.setdefault("empty_entries", []).append(j)
                    continue
                for i in tg:
                    for P in self.pos:
                        lvs = P["leaf"] if isinstance(P["leaf"], list) else [P["leaf"]]
                        if items[i]["leaf"] in lvs and P["pos"] not in pos_of.get(i, []):
                            pos_of.setdefault(i, []).append(P["pos"])
                if e.get("region"):
                    out.append(make(vn, tg, e.get("plane"), e["region"]))
                    continue
                for grp in clusters(vn, tg):
                    out.append(make(vn, grp, e.get("plane")))
        else:
            cand = []
            pref = {}
            for P, _c in hidden:
                if P.get("prefer"): pref.setdefault(P["prefer"], 0); pref[P["prefer"]] += 1
            vorder = sorted(self.LC_VIEWS, key=lambda v: (-pref.get(v, 0), self.LC_VIEWS.index(v)))
            for vn in vorder:
                for grp in clusters(vn, list(pos_of)):
                    c = make(vn, grp)
                    rg = c["region"]
                    cand.append(((-len(c["positions"]), round((rg[2] - rg[0]) * (rg[3] - rg[1]), 1),
                                  vorder.index(vn), grp[0]), c))
            out = [c for _s, c in sorted(cand, key=lambda q: q[0])]
        plan["candidates"] = [{"key": c["key"], "positions": sorted(c["positions"])} for c in out]
        self._lc_cands = out
        self.report["local_cut_plan"] = plan
        self._lc_plan_rec = plan
        return out

    def _cut_results(self):
        lc = self.d.get("local_cuts") or {}
        sig = self.cfg.get("local_cut_inputs")
        cur, old = {}, {}
        for r in lc.get("cuts") or []:
            if not isinstance(r, dict) or not r.get("key"): continue
            base, _sep, s_ = r["key"].rpartition("|")
            if not _sep: base, s_ = r["key"], ""
            if sig is None or s_ == sig[:12]: cur[base] = r
            else: old[base] = r
        return cur, old

    def _cut_away_of(self, acc):
        out = {}
        for c, r in acc:
            aff = set(r.get("cut") or []) | set(r.get("removed") or [])
            va = dict(r.get("visible_all") or {})
            for i, pts in (r.get("visible") or {}).items():
                va[i] = list(va.get(i, [])) + [p for p in pts if p not in va.get(i, [])]
            out.setdefault(c["view"], []).append((_lc.Region(self._wavy_of(c)), aff, va))
        return out

    def _wavy_of(self, c):
        return c.get("wavy") or _lc.wavy_polygon(c["region"], self._k_plan()[0], c.get("wave_amp") or _lc.WAVE_AMP)

    def _positions_lost(self, acc_prev, cand):
        c, r = cand
        aff = set(r.get("cut") or []) | set(r.get("removed") or [])
        if not aff: return []
        idx = self._index()
        saved = self.__dict__.get("_cut_away")
        lost = []

        def vis(P, acc_):
            self._cut_away = self._cut_away_of(acc_)
            self._others = {}
            return any(self._visible_point(it, vn)[0] for vn in self.LC_VIEWS for it in self._pos_items(P))
        try:
            for P in self.pos:
                if not any(idx[id(it)] in aff for it in self._pos_items(P)): continue
                if P["pos"] in c["positions"]: continue
                if vis(P, acc_prev) and not vis(P, acc_prev + [cand]):
                    lost.append(P["pos"])
        finally:
            self._cut_away = saved
            self._others = {}
        return lost

    def _accepted_cuts(self):
        if "_lc_acc" in self.__dict__: return self._lc_acc
        cands = self.local_cut_candidates()
        lc = self.d.get("local_cuts") or {}
        cur, old = self._cut_results()
        acc, cov, why = [], {}, {}
        plan = self.__dict__.get("_lc_plan_rec") or {}
        hidden = set(plan.get("hidden") or [])
        need = set(hidden)
        for c in cands: need |= set(c["positions"])
        if self._lc_sig_ok() is None and lc:
            plan["inputs"] = "не сверены (чертежу не передана подпись входных данных разрезов)"
        rej = []
        for c in cands:
            if c["positions"] and all(p_ in cov for p_ in c["positions"]): continue
            r = cur.get(c["key"])
            if r is None:
                if not lc:
                    reason = "в экспорте нет результата местных разрезов (assembly.local_cuts — выполните core/localcut.py)"
                elif c["key"] in old:
                    reason = ("результат разреза %s сделан для других признаков рассекания изделий или другого STEP "
                              "(экспорт устарел — повторите core/localcut.py)" % c["key"])
                elif lc.get("error"):
                    reason = "разрезы не строились: %s" % str(lc["error"]).strip().splitlines()[-1][:300]
                else:
                    reason = "в результате местных разрезов экспорта нет разреза %s (экспорт устарел — повторите core/localcut.py)" % c["key"]
                for p_ in c["positions"]: why.setdefault(p_, reason)
                continue
            if r.get("skipped"):
                for p_ in c["positions"]:
                    why.setdefault(p_, "разрез %s не строился FreeCAD: %s" % (c["key"], r["skipped"]))
                continue
            if r.get("error"):
                for p_ in c["positions"]:
                    why.setdefault(p_, "разрез %s не построен (FreeCAD): %s" % (c["key"], str(r["error"]).strip().splitlines()[-1][:160]))
                continue
            if r.get("section_errors"):
                txt = "; ".join("%s — %s" % (e.get("leaf") or e.get("item"), e.get("why")) for e in r["section_errors"][:3])
                for p_ in c["positions"]:
                    why.setdefault(p_, "разрез %s: сечение детали не построено (%s)" % (c["key"], txt))
                continue
            rg = c["region"]
            if any(a["view"] == c["view"] and rg[0] < a["region"][2] and a["region"][0] < rg[2] and rg[1] < a["region"][3]
                   and a["region"][1] < rg[3] for a, _r in acc):
                continue
            W = _lc.Region(self._wavy_of(c))
            gain = {}
            for p_, its in c["positions"].items():
                if p_ in cov: continue
                vis = [i for i in its if any(W.contains((q[0], q[1])) for q in (r.get("visible") or {}).get(str(i), []))]
                if vis: gain[p_] = vis
                else: why.setdefault(p_, "в разрезе %s изделие не видно (закрыто нерассекаемыми изделиями)" % c["key"])
            if not gain: continue
            lost = self._positions_lost(acc, (c, r))
            if lost:
                rej.append({"key": c["key"], "lost": lost})
                for p_ in gain:
                    why.setdefault(p_, "разрез %s отнял бы единственные видимые точки поз. %s" % (
                        c["key"], ", ".join(str(x) for x in lost)))
                continue
            for p_, its in gain.items():
                cov[p_] = (len(acc), its); why.pop(p_, None)
            acc.append((c, r))
        for p_ in need:
            if p_ not in cov and p_ not in why:
                why[p_] = "кандидатов разреза нет"
        if rej: plan["rejected"] = rej
        self._cut_away = self._cut_away_of(acc)
        self._others = {}
        self._lc_acc = (acc, cov, why)
        return self._lc_acc

    LC_HATCH_STEP = 2.0
    LC_HATCH_STEP_ALT = 3.0
    LC_HATCH_NARROW = (1.5, 1.0)
    LC_BLACK_W = 2.0
    LC_BLACK_GAP = 0.8
    LC_BLACK_STEP = 0.2

    @staticmethod
    def _secs_adjacent(sa, sb, tol=0.3):
        def bb(ls):
            xs = [q[0] for l in ls for q in l]; ys = [q[1] for l in ls for q in l]
            return min(xs), min(ys), max(xs), max(ys)
        A, B = bb(sa), bb(sb)
        if A[0] - tol > B[2] or B[0] - tol > A[2] or A[1] - tol > B[3] or B[1] - tol > A[3]: return False
        segs = [(l[j], l[(j + 1) % len(l)]) for l in sb for j in range(len(l))]
        for l in sa:
            for q in l:
                if not (B[0] - tol <= q[0] <= B[2] + tol and B[1] - tol <= q[1] <= B[3] + tol): continue
                if any(_lc.seg_dist(q, s0, s1) < tol for s0, s1 in segs): return True
        return False

    def _hatch_plan(self, secs):
        plan, adj, _black = self._hatch_sheet([secs], 1.0)
        return plan, adj

    def _hatch_sheet(self, cuts_secs, k, regions=None):
        tol = 0.3
        mats = self.cfg.get("hatch_materials") or {}
        items = self.d["items"]
        nonmetal = lambda i: mats.get(items[i]["leaf"]) == "nonmetal" if i < len(items) else False
        area, adj, loops = {}, {}, {}
        for n_, secs in enumerate(cuts_secs):
            for i, ls in secs.items():
                area[i] = area.get(i, 0.0) + sum(abs(_lc.poly_area(l)) for l in ls)
                loops.setdefault(i, []).extend((n_, j, l) for j, l in enumerate(ls))
                adj.setdefault(i, [])
            ids = sorted(secs)
            for a in ids:
                for b in ids:
                    if a != b and b not in adj[a] and self._secs_adjacent(secs[a], secs[b], tol):
                        adj[a].append(b)
        order = sorted(area, key=lambda i: (-area[i], i))
        adj = {i: [j for j in order if j in adj[i]] for i in order}

        def lines(l, st, ang):
            return len(_lc.hatch_segments([[(x * k, y * k) for x, y in l]], st, ang))
        def width(l):
            h = sum(math.hypot(l[q][0] - l[q - 1][0], l[q][1] - l[q - 1][1]) for q in range(len(l))) * k / 2
            A = abs(_lc.poly_area(l)) * k * k
            disc = h * h - 4 * A
            return (h - math.sqrt(disc)) / 2 if disc >= 0 else math.sqrt(A)
        def hole(i, n_, l):
            return sum(1 for m_, _j, o in loops[i] if m_ == n_ and o is not l and _lc.inside(o, l[0])) % 2 == 1
        def clipped(n_, l):
            if not regions: return False
            x0, y0, x1, y1 = regions[n_]
            return any(abs(q[0] - x0) < 1e-3 or abs(q[0] - x1) < 1e-3 or abs(q[1] - y0) < 1e-3 or abs(q[1] - y1) < 1e-3
                       for q in l)
        plan, black = {}, {}
        for i in order:
            for n_, j, l in loops[i]:
                if width(l) < self.LC_BLACK_W and not hole(i, n_, l) and not clipped(n_, l):
                    black.setdefault(i, set()).add((n_, j))
            hl = [l for n_, j, l in loops[i] if (n_, j) not in black.get(i, ())]
            steps = [st for st in (self.LC_HATCH_STEP, self.LC_HATCH_STEP_ALT) + self.LC_HATCH_NARROW
                     if all(lines(l, st, a_) >= 2 for l in hl for a_ in (45.0, 135.0))]
            if not steps:
                steps = [self.LC_HATCH_NARROW[-1]]
            best = None
            for ang in (45.0, 135.0):
                for st in steps:
                    if nonmetal(i):
                        clash = sum(1 for j in adj[i] if j in plan and plan[j][1] == st and nonmetal(j))
                        clash += sum(1 for j in adj[i] if j in plan and not nonmetal(j) and plan[j] == (ang, st))
                        same_slope = 0
                    else:
                        clash = sum(1 for j in adj[i] if j in plan and plan[j] == (ang, st))
                        same_slope = sum(1 for j in adj[i] if j in plan and plan[j][0] == ang)
                    key = (clash, same_slope, steps.index(st), ang != 45.0)
                    if best is None or key < best[0]: best = (key, (ang, st))
            plan[i] = best[1]
        return plan, adj, black

    def _draw_cuts_prepare(self, acc, k):
        cache = self.__dict__.setdefault("_lc_prep", {})
        if k in cache: return cache[k]
        geo = self.__dict__.setdefault("_lc_geo", [])
        mats = self.cfg.get("hatch_materials") or {}
        items = self.d["items"]
        k_plan, _src = self._k_plan()
        if not geo:
            for c, r in acc:
                wavy = self._wavy_of(c)
                R = _lc.Region(wavy)
                lines = {key: [p_ for pl in (r.get("lines") or {}).get(key, []) for p_ in _lc.clip_polyline(pl, [R], True)]
                         for key in ("vh", "vs")}
                secs = {}
                for s_ in r.get("sections") or []:
                    secs.setdefault(s_["item"], []).extend([l for l in s_["loops"] if len(l) > 2])
                secs = {i: ls for i, ls in secs.items() if ls}
                geo.append({"view": c["view"], "cand": c, "res": r, "wavy_v": wavy, "region_v": R, "lines": lines,
                            "secs": secs, "covers_v": r.get("covers") or [],
                            "material": _lc.TriSet(r.get("material") or [], cell=5.0)})
        hp, adj, black = (self._hatch_sheet([g["secs"] for g in geo], k, [g["cand"]["region"] for g in geo])
                          if geo else ({}, {}, {}))
        out = []
        for n_, g in enumerate(geo):
            c, r = g["cand"], g["res"]
            rec = {"view": c["view"], "key": c["key"], "plane": c["plane"], "region": c["region"],
                   "positions": sorted(p_ for p_ in c["positions"]),
                   "cut": sorted({items[i]["leaf"] for i in r.get("cut") or []}),
                   "whole": sorted({items[i]["leaf"] for i in r.get("whole") or []}),
                   "uncut_9_6": [{"leaf": e.get("leaf"), "why": e.get("why")} for e in r.get("uncut_9_6") or []],
                   "removed": len(r.get("removed") or []),
                   "wave_sheet_amp": round((c.get("wave_amp") or _lc.WAVE_AMP) * k / k_plan, 3),
                   "hatch": [{"item": i, "leaf": items[i]["leaf"], "angle": hp[i][0], "step": hp[i][1],
                              "material": mats.get(items[i]["leaf"]) or "metal",
                              "black": sorted(j for m_, j in black.get(i, ()) if m_ == n_),
                              "adjacent": [items[j]["leaf"] for j in adj.get(i, [])]} for i in sorted(g["secs"])]}

            cl = [s_ for s_ in self.wave_clash(c["view"], c["region"], k_plan,
                                               self._segs_of_lines(list((r.get("lines") or {}).get("vh", []))
                                                               + list((r.get("lines") or {}).get("vs", []))),
                                               W=g["wavy_v"])]
            rec["wave_clash"] = cl
            out.append(dict(g, hatch=hp, adj=adj, black={i: {j for m_, j in b if m_ == n_} for i, b in black.items()},
                            record=rec))
        cache[k] = out
        return out

    def _draw_cut(self, sh, d_, org, k):
        T = sh.thin()
        trf = lambda pts: [(org[0] + x * k, org[1] + y * k) for x, y in pts]
        for pl in d_["lines"]["vh"]: sh.poly(trf(pl), S)
        for pl in d_["lines"]["vs"]: sh.poly(trf(pl), T)
        Rs = _lc.Region(trf(d_["wavy_v"]))
        covers = _lc.TriSet([trf(t_) for t_ in d_["covers_v"]], cell=3.0) if d_["covers_v"] else None
        n = 0
        segs_all = []
        mats = self.cfg.get("hatch_materials") or {}
        for i, ls in sorted(d_["secs"].items()):
            ang, st = d_["hatch"][i]
            blk = d_["black"].get(i, set())

            holes = {j for j, l in enumerate(ls) if sum(1 for m, o in enumerate(ls) if m != j and _lc.inside(o, l[0])) % 2}
            polys = [trf(l) for j, l in enumerate(ls) if j not in blk]
            fams = [ang]
            if mats.get(self.d["items"][i]["leaf"]) == "nonmetal":
                fams.append(ang + 90.0)
            for a_ in fams:
                if not polys: break
                for p_, q_ in _lc.keep_segments(_lc.hatch_segments(polys, st, a_), Rs, covers):
                    sh.line(p_[0], p_[1], q_[0], q_[1], T); n += 1
                    segs_all.append((p_, q_, a_))
            if blk:
                bpolys = [trf(l) for j, l in enumerate(ls) if j in blk or j in holes]
                near = [(trf([a])[0], trf([b])[0]) for j in d_["adj"].get(i, []) if j in d_["secs"]
                        for l in d_["secs"][j] for a, b in zip(l, l[1:] + l[:1])]
                gap = self.LC_BLACK_GAP / 2 + 0.05
                avoid = (lambda p, near=near, gap=gap: any(_lc.seg_dist(p, a, b) < gap for a, b in near)) if near else None
                for p_, q_ in _lc.keep_segments(_lc.hatch_segments(bpolys, self.LC_BLACK_STEP, ang), Rs, covers,
                                                res=0.1, avoid=avoid):
                    sh.line(p_[0], p_[1], q_[0], q_[1], T); n += 1

        W = d_["wavy_v"]
        run = []
        drawn = 0
        for j in range(len(W)):
            a, b = W[j], W[(j + 1) % len(W)]
            m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if d_["material"].covers(m):
                if not run: run = [a]
                run.append(b)
            else:
                if len(run) > 1: sh.poly(trf(run), T); drawn += 1
                run = []
        if len(run) > 1: sh.poly(trf(run), T); drawn += 1
        d_["record"]["hatch_strokes"] = n
        d_["record"]["wavy_pieces"] = drawn
        d_["hatch_segs"] = segs_all

    def _cut_anchor(self, d_, its, k):
        r = d_["res"]
        segs = [(pl[j], pl[j + 1]) for key in ("vh", "vs") for pl in d_["lines"][key] for j in range(len(pl) - 1)]
        W = d_["wavy_v"]
        segs += [(W[j], W[(j + 1) % len(W)]) for j in range(len(W))]
        ranked = []
        for i in its:
            for x, y, *_z in (r.get("visible") or {}).get(str(i), []):
                if not d_["region_v"].contains((x, y)): continue
                cl = min((_lc.seg_dist((x, y), a, b) for a, b in segs), default=1e9) * k
                ranked.append(((round(cl, 2), -i, -x, -y), i, (x, y)))
        if not ranked: return None
        ranked.sort(reverse=True)
        best = ranked[0]
        for _key, i, q in ranked:
            self._proof[(i, d_["view"], q)] = "cut"

        self._cut_more = [q for key, i, q in ranked[1:] if i == best[1] and (key[0] >= 0.8 or key[0] >= best[0][0] / 2)][:9]
        return (best[0][0], d_["view"], self.d["items"][best[1]], best[2])

    AUTO_FORMATS = ("A4", "A3", "A2", "A1", "A0")
    PROBE_FAR = 1.0e5

    def render(self, doc, tb):
        cfg = self.cfg
        if cfg.get("scale") and cfg.get("format"):
            sc, fmt = tuple(cfg["scale"]), cfg["format"]
            k = sc[0] / sc[1]
            x0, y0, x1, y1 = self._frame_of(fmt)
            fx0, _fy0, _fx1, fy1 = field_of((x0, y0, x1, y1))
            V = self.d["views"]
            bm, bl, lf = V["main"]["bb"], V["below"]["bb"], V["left"]["bb"]
            gap = cfg.get("gap", 60)
            wm, hm = bm[2] - bm[0], bm[3] - bm[1]
            hb = bl[3] - bl[1]
            ox = fx0 + cfg.get("margin_left", 40)
            oy_top = fy1 - cfg.get("margin_top", 45)
            main_org = (ox - bm[0] * k, oy_top - hm * k - bm[1] * k)
            below_org = (main_org[0], oy_top - hm * k - gap - hb * k - bl[1] * k)
            left_org = (ox + wm * k + gap - lf[0] * k, main_org[1])
            orgs = {"main": main_org, "below": below_org, "left": left_org}
            fit = {"auto": False, "format": fmt, "scale": scale_text(sc)}
        else:
            fmt, sc, orgs, fit = self._auto_fit(tb)
        rep_ = self._draw(doc, tb, fmt, sc, orgs)
        rep_["fit"] = fit
        return rep_

    @staticmethod
    def _frame_of(fmt):
        return frame_of(fmt)

    def _probe(self, tb, fmt, sc, orgs, far=False):
        import io
        d = Doc(io.BytesIO())
        self.report = {"warnings": [], "notes": []}
        r = self._draw(d, tb, fmt, sc, orgs, big=far)
        return r, r["anno"]

    def _extents(self, anno, vb):
        E = {vn: list(b) for vn, b in vb.items()}

        def add(vn, bx):
            e = E[vn]
            e[0] = min(e[0], bx[0]); e[1] = min(e[1], bx[1]); e[2] = max(e[2], bx[2]); e[3] = max(e[3], bx[3])
        for d_ in anno["dims"]:
            if d_.get("view") in E:
                for a, b in d_["segs"]:
                    add(d_["view"], (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
                add(d_["view"], d_["box"])
        for l_ in anno["leaders"]:
            (x, y), (xt, yt) = l_["seg"]
            vn = next((v for v, b in vb.items() if b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1), None)
            if vn is None:
                continue
            add(vn, (min(x, xt), min(y, yt), max(x, xt), max(y, yt)))
            (sa, sb) = l_["shelf"]
            add(vn, (min(sa[0], sb[0]), min(sa[1], sb[1]), max(sa[0], sb[0]), max(sa[1], sb[1])))
            add(vn, l_["box"])
        for key, bx in anno["boxes"]:
            if isinstance(key, str) and key.startswith("travel:") and key[7:] in E:
                add(key[7:], bx)
        return {vn: tuple(e) for vn, e in E.items()}

    def _auto_fit(self, tb):
        cfg = self.cfg
        V = self.d["views"]
        vns = ("main", "below", "left")
        fmts = [cfg["format"]] if cfg.get("format") else list(cfg.get("_auto_formats") or self.AUTO_FORMATS)
        scs = [tuple(cfg["scale"])] if cfg.get("scale") else [tuple(x) for x in SCALES]

        kmin = cfg.get("min_scale") if not cfg.get("scale") else None
        gmin = float(cfg.get("gap", 0) or 0)
        pin = (cfg.get("margin_left"), cfg.get("margin_top"))
        cache = {}

        def extents(sc):
            if sc not in cache:
                k = sc[0] / sc[1]
                far = self.PROBE_FAR
                orgs = {"main": (far, far), "below": (far, 3 * far), "left": (3 * far, far)}
                r, anno = self._probe(tb, "A0", sc, orgs, far=True)
                E = self._extents(anno, r["views"])
                rel = {}
                for vn in vns:
                    o = orgs[vn]
                    rel[vn] = tuple(v - o[i % 2] for i, v in enumerate(E[vn]))
                cache[sc] = (rel, r["tt_top"] - r["tt_bottom"])
            return cache[sc]

        def compose(sc):
            k = sc[0] / sc[1]
            rel, tth = extents(sc)
            bm, bl, lf = V["main"]["bb"], V["below"]["bb"], V["left"]["bb"]
            bx = lambda vn, o: (o[0] + V[vn]["bb"][0] * k, o[1] + V[vn]["bb"][1] * k, o[0] + V[vn]["bb"][2] * k,
                                o[1] + V[vn]["bb"][3] * k)
            om = (0.0, 0.0)

            yb = min(rel["main"][1] - EXP_GAP - rel["below"][3], bm[1] * k - gmin - bl[3] * k)

            xl = max(rel["main"][2] + EXP_GAP - rel["left"][0], bm[2] * k + gmin - lf[0] * k)
            ob, ol = (0.0, yb), (xl, 0.0)
            ex = {"main": rel["main"], "below": _shr(rel["below"], *ob), "left": _shr(rel["left"], *ol)}

            eb, el = ex["below"], ex["left"]
            if eb[2] + EXP_GAP > el[0] and eb[3] + EXP_GAP > el[1]:
                ob = (0.0, ob[1] - (eb[3] + EXP_GAP - el[1]))
                ex["below"] = _shr(rel["below"], *ob)
            return {"main": om, "below": ob, "left": ol}, ex, tth

        tried = []
        for fmt in fmts:
            x0, y0, x1, y1 = self._frame_of(fmt)
            field = field_of((x0, y0, x1, y1))
            for sc in scs:
                k = sc[0] / sc[1]
                if kmin and k < kmin - 1e-9:
                    tried.append((fmt, scale_text(sc), "меньше наименьшего масштаба %s (cfg min_scale)" % num(kmin)))
                    continue
                small = self._too_small(k)
                if small:
                    tried.append((fmt, scale_text(sc), "поз. %s: изображение изделия меньше %s мм на всех видах — "
                                  "выноску не к чему подвести (ГОСТ 2.303, табл. 2)" % (", ".join(map(str, small[:6])),
                                                                                      num(MIN_GAP))))
                    continue
                raw = sum((V[vn]["bb"][2] - V[vn]["bb"][0]) * k for vn in ("main", "left"))
                if raw > field[2] - field[0] or sum((V[vn]["bb"][3] - V[vn]["bb"][1]) * k for vn in ("main", "below")) > field[3] - field[1]:
                    continue
                rel_o, ex, tth = compose(sc)
                col_x = x1 - block_size()[0]
                tt_bot = y0 + block_size()[1] + cfg.get("tt_gap", 15)
                obs = [(col_x - 5, y0, x1, tt_bot + tth + 8)]
                rects = list(ex.values())
                fixed = None
                if pin[0] is not None or pin[1] is not None:
                    bmk = V["main"]["bb"]
                    ce = _ext_of(rects)

                    fx = field[0] + float(pin[0]) - bmk[0] * k if pin[0] is not None else None
                    fy = field[3] - float(pin[1]) - bmk[3] * k if pin[1] is not None else None
                    if fx is None or fy is None:
                        free = place_body(field, obs, rects, ((field[0] + col_x - 5) / 2, (field[1] + field[3]) / 2))
                        if free is None:
                            continue
                        fx = free[0] if fx is None else fx; fy = free[1] if fy is None else fy
                    fixed = (fx, fy)
                tgt = (((field[0] + col_x - 5) / 2) if fmt != "A4" else (field[0] + field[2]) / 2,
                       (field[1] + field[3]) / 2 if fmt != "A4" else (obs[0][3] + field[3]) / 2)
                d = place_body(field, obs, rects, tgt, fixed=fixed)
                if d is None:
                    continue
                orgs = {vn: (rel_o[vn][0] + d[0], rel_o[vn][1] + d[1]) for vn in vns}
                ok, why = self._check_probe(tb, fmt, sc, orgs, field, obs)
                tried.append((fmt, scale_text(sc), why))
                if ok:
                    self.report = {"warnings": [], "notes": []}
                    return fmt, sc, orgs, {"auto": True, "format": fmt, "scale": scale_text(sc),
                                           "rejected": [t_ for t_ in tried if t_[2]]}

        fmt = fmts[-1]
        sc = next((x for x in reversed(scs) if not kmin or x[0] / x[1] >= kmin - 1e-9), scs[0])
        rel_o, ex, tth = compose(sc)
        x0, y0, x1, y1 = self._frame_of(fmt)
        ce = _ext_of(list(ex.values()))
        d = (x0 + 3 - ce[0], field_of((x0, y0, x1, y1))[3] - ce[3])
        orgs = {vn: (rel_o[vn][0] + d[0], rel_o[vn][1] + d[1]) for vn in vns}
        self.report = {"warnings": [], "notes": []}
        self.warn("сборочный чертёж: виды с размерами и выносками не помещаются ни на одном формате из %s ни в "
                  "одном масштабе из %s — принят %s, %s; проверьте лист (cfg format / scale)"
                  % (", ".join(fmts), ", ".join(scale_text(x) for x in scs), fmt, scale_text(sc)))
        return fmt, sc, orgs, {"auto": True, "format": fmt, "scale": scale_text(sc), "rejected": tried}

    def _too_small(self, k):
        byleaf = {}
        for it in self.d["items"]:
            byleaf.setdefault(it["leaf"], []).append(it)
        out = []
        for P in self.pos:
            leaves = P["leaf"] if isinstance(P["leaf"], list) else [P["leaf"]]
            its = [it for lf_ in leaves for it in byleaf.get(lf_, [])]
            if not its:
                continue
            best = 0.0
            for it in its:
                for vn in ("main", "below", "left"):
                    if vn not in self.d["frames"]:
                        continue
                    b = self._pbox(it, vn)
                    best = max(best, min(b[2] - b[0], b[3] - b[1]) * k)
            if best < MIN_GAP - 1e-9:
                out.append(P["pos"])
        return out

    def _check_probe(self, tb, fmt, sc, orgs, field, obs):
        try:
            r, anno = self._probe(tb, fmt, sc, orgs)
        except ContentRuleError as e:
            return False, str(e)[:120]
        boxes = list(r["views"].values()) + [d_["box"] for d_ in anno["dims"]] + [l_["box"] for l_ in anno["leaders"]]
        for d_ in anno["dims"]:
            boxes += [(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])) for a, b in d_["segs"]]
        for l_ in anno["leaders"]:
            (a, b) = l_["seg"]
            boxes.append((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
        for bx in boxes:
            if bx[0] < field[0] - 0.5 or bx[1] < field[1] - 0.5 or bx[2] > field[2] + 0.5 or bx[3] > field[3] + 0.5:
                return False, "за полем листа"
            for o in obs:
                if boxes_overlap(bx, (o[0] + 5, o[1], o[2], o[3] - 8)):
                    return False, "на ТТ / основной надписи"
        if r.get("leader_crossings"):
            return False, "выноски пересекаются"
        return True, None

    def _draw(self, doc, tb, fmt, sc, orgs, big=False):
        cfg = self.cfg
        self._others = {}
        k = sc[0] / sc[1]
        tb = dict(tb); tb["scale"] = scale_text(sc)
        sh = doc.new(fmt, fmt != "A4", "drawing", tb, 1, cfg.get("sheets", 1))
        if big:
            sh.w = sh.h = 4 * self.PROBE_FAR
        T = sh.thin()
        V = self.d["views"]
        acc, cov, why = self._accepted_cuts()
        lc_draw = self._draw_cuts_prepare(acc, k)
        plan_ = self.__dict__.get("_lc_plan_rec") or {}
        for w_ in plan_.get("warnings") or []:
            self.warn(w_)
        for d_ in lc_draw:
            if d_["record"].get("wave_clash"):
                self.report["notes"].append("местный разрез %s: волнистая линия идёт по параллельной линии изображения "
                                            "у сторон %s (ГОСТ 2.305-2008, п. 6.12)" % (
                                                d_["record"]["key"], ", ".join(sorted({str(s_) for s_, _v in d_["record"]["wave_clash"]}))))
        for vn, org in orgs.items():
            v = V[vn]

            sh.anno().setdefault("images", {})[vn] = {
                "org": (float(org[0]), float(org[1])), "k": float(k), "kind": "view",
                "frame": [list(map(float, x_)) for x_ in self._frame(vn)],
                "box": (org[0] + v["bb"][0] * k, org[1] + v["bb"][1] * k, org[0] + v["bb"][2] * k, org[1] + v["bb"][3] * k)}
            trf = lambda pts, org=org: [(org[0] + x * k, org[1] + y * k) for x, y in pts]
            regs = [d_["region_v"] for d_ in lc_draw if d_["view"] == vn]
            for key, t_ in (("vh", S), ("vo", S), ("vs", T)):
                for pl in v.get(key, []):
                    if regs:
                        for piece in _lc.clip_polyline(pl, regs, False): sh.poly(trf(piece), t_)
                    else:
                        sh.poly(trf(pl), t_)
            for d_ in lc_draw:
                if d_["view"] == vn: self._draw_cut(sh, d_, org, k)
        self.report["local_cut_plan"] = self.__dict__.get("_lc_plan_rec") or self.report.get("local_cut_plan")
        self.report["local_cuts"] = [d_["record"] for d_ in lc_draw]
        vb = {vn: (orgs[vn][0] + V[vn]["bb"][0] * k, orgs[vn][1] + V[vn]["bb"][1] * k,
                   orgs[vn][0] + V[vn]["bb"][2] * k, orgs[vn][1] + V[vn]["bb"][3] * k) for vn in orgs}
        if cfg.get("simplified_fasteners"):
            if not any("vh" in it for it in self.d["items"]):
                self.warn("упрощённый крепёж (ГОСТ 2.315) не выполнен: в экспорте нет геометрии видов по деталям "
                          "(assembly.items[i]['vh'][view] — полилинии изделия на каждом виде), без неё нельзя "
                          "убрать подробное изображение винтов из общего вида")

        dims = list(cfg.get("dims", []))
        if cfg.get("overall_dims", True):
            auto = self._overall(dims)
            for a_ in auto: a_["auto"] = True
            dims += auto
        reqs = []
        for dm in dims:
            vn = dm["view"]; org = orgs[vn]
            p1 = self.proj(dm["p1"], vn); p2 = self.proj(dm["p2"], vn)
            reqs.append(self._dim_req(vn, (org[0] + p1[0] * k, org[1] + p1[1] * k),
                                      (org[0] + p2[0] * k, org[1] + p2[1] * k), dm["off"], dm["text"],
                                      dm.get("horizontal"), "auto" if dm.get("auto") else "cfg"))
        for tv in cfg.get("travel", []):
            r_ = self._travel(sh, tv, orgs, k, vb)
            if r_: reqs.append(r_)
        if cfg.get("dim_layout", "spread") == "spread":
            self._spread_dims(reqs, vb)
        for r_ in reqs:
            sh.dim_linear(r_["p1"], r_["p2"], 0, r_["text"], horizontal=r_["hor"], view=r_["view"], at=r_["pos"])
        self._dim_crossings(sh)
        dimsegs = [s for d_ in sh.anno()["dims"] for s in d_["segs"]]

        byleaf = {}
        for it in self.d["items"]: byleaf.setdefault(it["leaf"], []).append(it)
        anchors = []
        report = []
        for P in self.pos:
            leaves = P["leaf"] if isinstance(P["leaf"], list) else [P["leaf"]]
            cands = [it for lf_ in leaves for it in byleaf.get(lf_, [])]
            if P.get("sub"):
                cands = [c for c in cands if c["sub"].startswith(P["sub"])] or cands
            best = None
            order = [P["prefer"]] if P.get("prefer") else []
            order += [v for v in ("main", "below", "left") if v not in order]
            cut_none = None
            if P["pos"] in cov:
                best = self._cut_anchor(lc_draw[cov[P["pos"]][0]], cov[P["pos"]][1], k)
                if best is not None: order = []
                else: cut_none = lc_draw[cov[P["pos"]][0]]["cand"]["key"]
            for vn in order:
                for it in cands:
                    vis, pt, area = self._visible_point(it, vn)
                    if vis:
                        sc_ = area * (3 if vn == P.get("prefer") else 1)
                        if best is None or sc_ > best[0]: best = (sc_, vn, it, pt)
                if best and best[1] == P.get("prefer"): break
            if best is None and cands:
                o0 = order[0] if order else "main"
                it = cands[0]; x, y, z = self.proj(it["c"], o0)
                best = (0, o0, it, (x, y))
                self.warn("поз. %s: точка изделия не видна ни на одном виде по габаритам — выноска условная" % P["pos"])
                if P["pos"] in why:
                    self.report["notes"].append("поз. %s: местный разрез не построен — %s" % (P["pos"], why[P["pos"]]))
                elif cut_none:
                    self.report["notes"].append("поз. %s: местный разрез %s не дал видимой точки изделия внутри "
                                                "волнистой линии" % (P["pos"], cut_none))
                elif self._on_image():
                    self.report["notes"].append("поз. %s: ни одна точка габарита изделия не лежит на его изображении "
                                                "(проекция тел, FreeCAD local_cuts.on_image)" % P["pos"])
            if best is None:
                report.append((P["pos"], "NO ITEM")); self.warn("поз. %s: изделие %s не найдено" % (P["pos"], leaves)); continue
            _, vn, it, (x, y) = best
            X, Y = orgs[vn][0] + x * k, orgs[vn][1] + y * k
            ii = self._index()[id(it)]

            pts = [(X, Y)]
            prf = [self._proof.get((ii, vn, (x, y)), "conditional" if (P["pos"] not in cov and best[0] == 0) else "bbox")]
            more = []
            if not order and not cfg.get("_debug_first_point"):
                more = list(getattr(self, "_cut_more", []))
            if order and not cfg.get("_debug_first_point"):
                more = [q for q in self._visible_point(it, vn, every=True) if q != (x, y)]
            for px, py in more:
                pts.append((orgs[vn][0] + px * k, orgs[vn][1] + py * k))
                prf.append(self._proof.get((ii, vn, (px, py)), "bbox"))
            ob = self._pbox(it, vn)
            own = (orgs[vn][0] + ob[0] * k, orgs[vn][1] + ob[1] * k, orgs[vn][0] + ob[2] * k, orgs[vn][1] + ob[3] * k)
            anchors.append({"pos": P["pos"], "group": P.get("group"), "view": vn, "X": X, "Y": Y, "pts": pts,
                            "own": own, "proofs": prf})
            report.append((P["pos"], vn, it["leaf"]))

        items = []
        grouped = {}
        for a in anchors:
            if a["group"] is not None: grouped.setdefault(a["group"], []).append(a)
            else: items.append({"labels": [str(a["pos"])], "view": a["view"], "X": a["X"], "Y": a["Y"], "pts": a["pts"],
                                "own": a["own"], "proofs": a["proofs"]})
        for gk, lst in grouped.items():
            lst.sort(key=lambda a: a["pos"])
            a0 = lst[0]
            items.append({"labels": [str(a["pos"]) for a in lst], "view": a0["view"], "X": a0["X"], "Y": a0["Y"],
                          "pts": a0["pts"], "own": a0["own"], "proofs": a0["proofs"]})
        self._route = (orgs, k, lc_draw)
        self._place_leaders(sh, items, vb, dimsegs)
        self._leader_proofs(items)

        tr = list(cfg.get("tr", []))
        auto = []
        if any("*" in d_["text"] for d_ in sh.anno()["dims"]) and not any("для справок" in (x["text"] if isinstance(x, dict) else x) for x in tr):
            auto.append({"text": "* Размеры для справок.", "group": "dims"})
        ordered = tt_order(tr, auto, cfg.get("tt_infer", True))
        tt = [s_ for g_, s_, src in ordered]
        tc = list(cfg.get("tech_char", []))
        col_x = sh.x1 - block_size()[0]
        tt_bot = sh.y0 + block_size()[1] + cfg.get("tt_gap", 15)
        top = draw_tt_column(sh, col_x, tt_bot, tt, tc)
        for t in cfg.get("notes", []):
            sh.text(t["x"], t["y"], t["text"], t.get("size", 3.5))
        self.report.update({"report": report, "views": vb, "tt": tt, "tt_order": [(g_, s_[:60]) for g_, s_, src in ordered],
                            "anno": sh.anno(), "sheet": (sh.x0, sh.y0, sh.x1, sh.y1), "tt_bottom": tt_bot, "tt_top": top,
                            "col_x": col_x, "visibility": "proj" if any("proj" in it for it in self.d["items"]) else "bbox",
                            "dims": [(d_["text"], d_["view"]) for d_ in sh.anno()["dims"]]})
        return self.report

    def _overall(self, dims):
        exact_ = self.d.get("tbb")
        bb = exact_ or self.d["bb"]
        E = [(1, 0, 0), (0, 1, 0), (0, 0, 1)]
        have = []
        for dm in dims:
            d = [dm["p2"][i] - dm["p1"][i] for i in range(3)]
            have.append((d, _pnum(dm["text"])))
        out = []
        for ax in range(3):
            ext = bb[ax + 3] - bb[ax]
            if any(abs(abs(d[ax]) - ext) < 0.6 and v is not None and abs(v - ext) < 0.6 for d, v in have):
                continue
            for vn in ("main", "left", "below"):
                r, u, t = self._frame(vn)
                if abs(dot(E[ax], t)) > 1e-6: continue
                hor = abs(dot(E[ax], r)) > 0.5
                o = next(i for i in range(3) if i != ax and abs(dot(E[i], t)) < 1e-6)
                q = dot(E[o], u if hor else r)
                p1 = [bb[0], bb[1], bb[2]]
                p1[o] = bb[o] if q > 0 else bb[o + 3]
                p2 = list(p1); p2[ax] = bb[ax + 3]
                txt_ = num(_record(ext), 4) if exact_ else num(ext, 1)
                out.append({"view": vn, "p1": p1, "p2": p2, "off": -12 if hor else 12, "text": txt_ + "*",
                            "horizontal": hor})
                break
        return out

    def _travel(self, sh, tv, orgs, k, vb):
        vn = tv["view"]; org = orgs[vn]
        its = [it for it in self.d["items"] if (tv.get("sub") and it["sub"].startswith(tv["sub"])) or it["leaf"] in tv.get("leaves", [])]
        if not its: self.warn("ход: подвижные изделия не найдены (%s)" % tv.get("sub")); return
        boxes = [self._pboxes(it, vn) for it in its]
        x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes); x1 = max(b[2] for b in boxes); y1 = max(b[3] for b in boxes)
        r, u, t = self._frame(vn)
        ax = tv["axis"]; dx, dy = dot(ax, r), dot(ax, u)
        T = sh.thin()
        pts = []
        for s in tv["range"]:
            X0, Y0 = org[0] + (x0 + dx * s) * k, org[1] + (y0 + dy * s) * k
            X1, Y1 = org[0] + (x1 + dx * s) * k, org[1] + (y1 + dy * s) * k
            for a, b in (((X0, Y0), (X1, Y0)), ((X1, Y0), (X1, Y1)), ((X1, Y1), (X0, Y1)), ((X0, Y1), (X0, Y0))):
                sh.chain_line(a[0], a[1], b[0], b[1], T, two_dots=True)
            pts.append((X0, Y0, X1, Y1))
            sh.anno()["boxes"].append(("travel:" + vn, (min(X0, X1), min(Y0, Y1), max(X0, X1), max(Y0, Y1))))
        hor = abs(dx) > abs(dy)
        off = -tv.get("off", 12) if hor else tv.get("off", 12)
        return self._dim_req(vn, (pts[0][0], pts[0][1]), (pts[1][0], pts[1][1]), off, tv["text"], hor, "travel")

    @staticmethod
    def _dim_req(vn, P1, P2, off, text, hor, src):
        (x1, y1), (x2, y2) = P1, P2
        if hor is None: hor = abs(x2 - x1) >= abs(y2 - y1)
        if hor:
            pos = y1 + off if abs(y1 - y2) < 1e-6 else ((max(y1, y2) + off) if off > 0 else (min(y1, y2) + off))
            span = abs(x2 - x1)
        else:
            pos = (min(x1, x2) - off) if off > 0 else (max(x1, x2) - off)
            span = abs(y2 - y1)
        return {"view": vn, "p1": P1, "p2": P2, "hor": hor, "pos": pos, "pos_req": pos, "text": text, "src": src,
                "span": span}

    def _spread_dims(self, reqs, vb):
        MIN_C, MIN_P = float(self.cfg.get("dim_contour_gap", 10.0)), float(self.cfg.get("dim_line_gap", 7.0))
        groups = {}
        for r_ in reqs:
            x0, y0, x1, y1 = vb[r_["view"]]
            if r_["hor"]:
                if r_["pos"] < y0 - 1e-6: side, edge, sg = "b", y0, -1
                elif r_["pos"] > y1 + 1e-6: side, edge, sg = "t", y1, 1
                else: continue
            else:
                if r_["pos"] < x0 - 1e-6: side, edge, sg = "l", x0, -1
                elif r_["pos"] > x1 + 1e-6: side, edge, sg = "r", x1, 1
                else: continue
            r_["dist"] = (r_["pos"] - edge) * sg
            groups.setdefault((r_["view"], r_["hor"], side), []).append((r_, edge, sg))
        moves = []
        for key, lst in groups.items():
            lst.sort(key=lambda q: (round(q[0]["span"], 3), q[0]["dist"]))
            prev = None
            for r_, edge, sg in lst:
                d = max(r_["dist"], MIN_C if prev is None else prev + MIN_P)
                if abs(d - r_["dist"]) > 1e-6:
                    moves.append("%s %s: %s → %s мм от изображения" % (key[0], r_["text"], num(r_["dist"], 1), num(d, 1)))
                r_["pos"] = edge + sg * d; r_["dist"] = d
                prev = d
        self.report["dim_layout"] = moves

    def _dim_crossings(self, sh):
        D = sh.anno()["dims"]
        n_ext, n_num = 0, 0
        for i, a in enumerate(D):
            for j, b in enumerate(D):
                if i == j: continue
                n_ext += sum(1 for p, q in a["ext"] for c, d in b["dline"] if segments_cross(p, q, c, d))
                bx = b["box"]
                n_num += sum(1 for p, q in a["segs"] if seg_hits_box(p, q, (bx[0] + 0.2, bx[1] + 0.2, bx[2] - 0.2, bx[3] - 0.2)))
        self.report["dim_crossings"] = {"ext_x_dimline": n_ext, "line_x_number": n_num}
        if n_ext or n_num:
            self.report["notes"].append("размеры: выносные пересекают чужие размерные линии %d раз, линии через "
                                        "размерные числа %d раз (ГОСТ 2.307 пп. 5.12, 5.31)" % (n_ext, n_num))

    def _pboxes(self, it, vn):
        b = self._pbox(it, vn); return b[:4]

    def _place_leaders(self, sh, items, vb, dimsegs):
        cfg = self.cfg
        size = cfg.get("leader_size", 5)
        step_label = size + 3
        w = max(max(sh.twidth(l_, size) for it in items for l_ in it["labels"]) + 2, 6) if items else 6
        self._w = w
        for it in items:
            vn = it["view"]; x0, y0, x1, y1 = vb[vn]
            it["side"] = "t" if vn == "main" else ("r" if it["X"] >= (x0 + x1) / 2 else "l")
        if getattr(self, "_route", None) and not cfg.get("_debug_first_point"):
            orgs_ = self._route[0]
            self._dim_key = tuple(sorted(
                (d_.get("view") or "", tuple((round(p[0] - orgs_[d_["view"]][0], 3), round(p[1] - orgs_[d_["view"]][1], 3),
                                              round(q[0] - orgs_[d_["view"]][0], 3), round(q[1] - orgs_[d_["view"]][1], 3))
                                             for p, q in d_["segs"]))
                for d_ in sh.anno()["dims"] if d_.get("view") in orgs_))
            self._optimise_leaders(items, vb, dimsegs, size, step_label)
        for (vn, sd), lst in self._leader_groups(items, vb).items():
            nd, segs, res = self._group_layout(vn, sd, lst, vb, dimsegs, size, step_label)
            if nd: self.report["notes"].append("выноски вида %s (%s): %d пересечений с размерными/выносными линиями" % (vn, sd, nd))
            for it in res:
                (xt, yt), shelf = it["end"], it["shelf"]
                if len(it["labels"]) > 1:
                    sh.leader_stack(it["X"], it["Y"], xt, yt, it["labels"], size, shelf=shelf)
                else:
                    sh.leader_pos(it["X"], it["Y"], xt, yt, it["labels"][0], size, shelf=shelf)
                sh.anno()["leaders"][-1].update({"view": vn, "own": it.get("own")})
        L = sh.anno()["leaders"]
        n = 0
        for i in range(len(L)):
            for j in range(i + 1, len(L)):
                if segments_cross(L[i]["seg"][0], L[i]["seg"][1], L[j]["seg"][0], L[j]["seg"][1]): n += 1
        self.report["leader_crossings"] = n
        if n: self.warn("выноски пересекаются: %d пар" % n)
        self._leader_metrics(L)

    def _leader_groups(self, items, vb):
        w = self._w
        byside = {}
        for it in items:
            byside.setdefault((it["view"], it["side"]), []).append(it)
        for key in list(byside):
            vn, sd = key
            if sd != "t": continue
            lst = byside[key]; x0, y0, x1, y1 = vb[vn]
            if len(lst) * (w + 4) > (x1 - x0) + 60:
                lst.sort(key=lambda it: -it["Y"])
                n_top = int(((x1 - x0) + 60) // (w + 4))
                byside[key] = lst[:n_top]; byside[(vn, "b")] = lst[n_top:]
        return byside

    def _group_layout(self, vn, sd, lst, vb, dimsegs, size, step_label):
        w = self._w
        x0, y0, x1, y1 = vb[vn]
        best = None
        if sd in ("t", "b"):
            if sd == "t":
                near = [max(a[1], b[1]) for a, b in dimsegs if max(a[1], b[1]) > y1 and min(a[0], b[0]) < x1 + 40 and max(a[0], b[0]) > x0 - 40]
                rows = [y1 + 12] + ([max(near) + 8] if near else [])
            else:
                near = [min(a[1], b[1]) for a, b in dimsegs if min(a[1], b[1]) < y0 and min(a[0], b[0]) < x1 + 40 and max(a[0], b[0]) > x0 - 40]
                rows = [y0 - 12 - size - 1] + ([min(near) - 10 - size] if near else [])
            for yt in rows:
                sl = self._row_slots(lst, x0, x1, w, yt)
                segs = self._uncross(lst, sl, True)
                nd = sum(1 for (p, q) in segs for a, b in dimsegs if segments_cross(p, q, a, b))
                if best is None or nd < best[0]: best = (nd, segs, [dict(it) for it in lst])
        else:
            side_x = [max(a[0], b[0]) if sd == "r" else min(a[0], b[0]) for a, b in dimsegs
                      if (max(a[0], b[0]) > x1 if sd == "r" else min(a[0], b[0]) < x0) and min(a[1], b[1]) < y1 and max(a[1], b[1]) > y0]
            cols = [x1 + 22 if sd == "r" else x0 - 22]
            if side_x: cols.append(max(side_x) + 10 if sd == "r" else min(side_x) - 10)
            for xt in cols:
                sl = self._col_slots(lst, y0, y1, step_label, xt)
                segs = self._uncross(lst, sl, False, side=sd)
                nd = sum(1 for (p, q) in segs for a, b in dimsegs if segments_cross(p, q, a, b))
                if best is None or nd < best[0]: best = (nd, segs, [dict(it) for it in lst])
        return best

    def _view_cost(self, vn, items, vb, dimsegs, size, step_label, fc_cache):
        cost = 0.0
        segs_all = []
        for (v_, sd), lst in self._leader_groups([it for it in items if it["view"] == vn], vb).items():
            nd, segs, res = self._group_layout(v_, sd, lst, vb, dimsegs, size, step_label)
            cost += 2.0 * nd
            for r_ in res:
                P, Q = (r_["X"], r_["Y"]), r_["end"]
                key = (round(P[0], 2), round(P[1], 2), round(Q[0], 2), round(Q[1], 2))
                if key not in fc_cache: fc_cache[key] = self._foreign(vn, P, Q, r_["own"])
                cost += fc_cache[key] + 0.002 * math.hypot(Q[0] - P[0], Q[1] - P[1])
                ang = math.degrees(math.atan2(abs(Q[1] - P[1]), abs(Q[0] - P[0])))
                if min(ang, 90.0 - ang) < 5.0: cost += 2.0
                if self._parallel_to_hatch(vn, P, Q): cost += 1.0e5
                segs_all.append((P, Q))
        for i in range(len(segs_all)):
            for j in range(i + 1, len(segs_all)):
                (a, b), (c, d) = segs_all[i], segs_all[j]
                dd = _lc.seg_seg_dist(a, b, c, d)
                if dd == 0.0: cost += 100.0
                elif dd < self.LEADER_NEAR: cost += 3.0
        return cost

    def _optimise_leaders(self, items, vb, dimsegs, size, step_label):
        orgs, k, _d = self._route
        cache = self.__dict__.setdefault("_route_cache", {})

        rel = lambda vn, p: (round(p[0] - orgs[vn][0], 3), round(p[1] - orgs[vn][1], 3))
        ck = (round(k, 6), tuple(tuple(it["labels"]) for it in items),
              tuple(sorted((vn, rel(vn, b[:2]), rel(vn, b[2:])) for vn, b in vb.items() if vn in orgs)),
              self.__dict__.get("_dim_key", ()))
        if ck in cache:
            for it in items:
                ch = cache[ck].get(tuple(it["labels"]))
                if ch:
                    sd, (rx, ry) = ch
                    it["side"] = sd; it["X"], it["Y"] = orgs[it["view"]][0] + rx, orgs[it["view"]][1] + ry
            return
        fc_cache = {}
        opts = {}
        for it in items:
            pts = []
            for P in it.get("pts") or [(it["X"], it["Y"])]:
                if all(math.hypot(P[0] - q[0], P[1] - q[1]) >= 2.0 for q in pts): pts.append(P)
            pts = pts[:10]

            opts[id(it)] = [(it["side"], P) for P in pts]
        views = sorted({it["view"] for it in items})
        cost = {vn: self._view_cost(vn, items, vb, dimsegs, size, step_label, fc_cache) for vn in views}
        for _pass in range(3):
            improved = False
            for it in items:
                if len(opts[id(it)]) <= 1: continue
                vn = it["view"]
                cur = (it["side"], (it["X"], it["Y"]))
                best = (cost[vn], cur)
                for sd, P in opts[id(it)]:
                    if (sd, P) == cur: continue
                    it["side"], (it["X"], it["Y"]) = sd, P
                    c_ = self._view_cost(vn, items, vb, dimsegs, size, step_label, fc_cache)
                    if c_ < best[0] - 1e-6: best = (c_, (sd, P))
                it["side"], (it["X"], it["Y"]) = best[1][0], best[1][1]
                if best[1] != cur:
                    cost[vn] = best[0]; improved = True
            if not improved: break
        cache[ck] = {tuple(it["labels"]): (it["side"], (round(it["X"] - orgs[it["view"]][0], 6),
                                                         round(it["Y"] - orgs[it["view"]][1], 6))) for it in items}

    LEADER_NEAR = 1.5

    def _line_index(self, vn):
        cache = self.__dict__.setdefault("_lidx", {})
        if vn in cache: return cache[vn]
        v = self.d["views"][vn]
        regs = [R for R, _aff, _va in (self.__dict__.get("_cut_away") or {}).get(vn, ())]
        idx = _lc.LineIndex(cell=4.0)
        for key in ("vh", "vo"):
            for pl in v.get(key, []):
                for a, b in zip(pl, pl[1:]):
                    m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                    if any(R.contains(m) for R in regs): continue
                    idx.add(tuple(a), tuple(b))
        for d_ in (getattr(self, "_route", None) or (None, None, []))[2]:
            if d_["view"] != vn: continue
            for pl in d_["lines"]["vh"]:
                for a, b in zip(pl, pl[1:]): idx.add(tuple(a), tuple(b))
        cache[vn] = idx
        return idx

    def _foreign(self, vn, P, Q, own):
        orgs, k, _d = self._route
        o = orgs[vn]
        p = ((P[0] - o[0]) / k, (P[1] - o[1]) / k); q = ((Q[0] - o[0]) / k, (Q[1] - o[1]) / k)
        bx = ((own[0] - o[0]) / k - 0.5, (own[1] - o[1]) / k - 0.5, (own[2] - o[0]) / k + 0.5, (own[3] - o[1]) / k + 0.5)
        return sum(1 for x, y in self._line_index(vn).crossings(p, q)
                   if not (bx[0] <= x <= bx[2] and bx[1] <= y <= bx[3]))

    HATCH_PARALLEL = 10.0

    def _parallel_to_hatch(self, vn, P, Q):
        orgs, k, lcd = getattr(self, "_route", None) or (None, None, [])
        if not lcd: return False
        o = orgs[vn]
        p = ((P[0] - o[0]) / k, (P[1] - o[1]) / k); q = ((Q[0] - o[0]) / k, (Q[1] - o[1]) / k)
        a = math.degrees(math.atan2(Q[1] - P[1], Q[0] - P[0])) % 180.0
        for d_ in lcd:
            if d_["view"] != vn: continue
            for i, ls in d_["secs"].items():
                ang = d_["hatch"][i][0]
                fams = [ang, ang + 90.0] if (self.cfg.get("hatch_materials") or {}).get(self.d["items"][i]["leaf"]) == "nonmetal" else [ang]
                if not any(min(abs(a - f % 180.0), 180.0 - abs(a - f % 180.0)) < self.HATCH_PARALLEL for f in fams): continue
                for l in ls:
                    R = _lc.Region(l)
                    if any(ins for _a, _b, ins in R.split(p, q)): return True
        return False

    def _leader_metrics(self, L):
        if not getattr(self, "_route", None): return
        vb = self.report.get("views") or {}
        foreign, nl, near = 0, 0, []
        for l_ in L:
            (P, Q) = l_["seg"]
            vn = l_.get("view")
            if vn is None: continue
            n_ = self._foreign(vn, P, Q, l_.get("own") or (P[0], P[1], P[0], P[1]))
            foreign += n_; nl += 1 if n_ else 0
        for i in range(len(L)):
            for j in range(i + 1, len(L)):
                a, b = L[i]["seg"], L[j]["seg"]
                if _lc.seg_seg_dist(a[0], a[1], b[0], b[1]) == 0.0: continue

                dm = min(_lc.seg_dist(((a[0][0] * (1 - t) + a[1][0] * t), (a[0][1] * (1 - t) + a[1][1] * t)), b[0], b[1])
                         for t in (0.25, 0.5, 0.75))
                if dm < self.LEADER_NEAR:
                    near.append(("/".join(L[i]["labels"]), "/".join(L[j]["labels"]), round(dm, 2)))
        par = ["/".join(l_["labels"]) for l_ in L if l_.get("view") and self._parallel_to_hatch(l_["view"], *l_["seg"])]
        self.report["leader_routing"] = {"foreign_crossings": foreign, "leaders_crossing_foreign": nl,
                                         "near_pairs": near, "parallel_to_hatch": par}
        for lb in par:
            self.warn("поз. %s: выноска проходит по штриховке местного разреза параллельно её линиям, другой точки "
                      "нет (ГОСТ Р 2.316-2023, п. 5.7)" % lb)
        if foreign:
            self.report["notes"].append("выноски: %d пересечений с изображениями других СЧ у %d выносок (ГОСТ Р 2.316-2023, "
                                        "п. 5.7: по возможности не пересекать; трассировка выбрала наименьшее)" % (foreign, nl))
        if near:
            self.report["notes"].append("выноски: %d пар ближе %s мм друг к другу (%s)" % (
                len(near), num(self.LEADER_NEAR, 1), ", ".join("%s–%s" % (a, b) for a, b, _d in near)))

    def _leader_proofs(self, items):
        proof, unproved = {}, []
        for it in items:
            pr = "bbox"
            for q, p_ in zip(it.get("pts") or [], it.get("proofs") or []):
                if abs(q[0] - it["X"]) < 1e-4 and abs(q[1] - it["Y"]) < 1e-4:
                    pr = p_; break
            lb = "/".join(it["labels"])
            proof[lb] = pr
            if pr == "bbox": unproved.append(lb)
        self.report["leader_points"] = {"proof": proof, "unproved": unproved}
        if unproved:
            self.report["notes"].append("выноски поз. %s: точка взята по габариту изделия — не доказано, что она лежит "
                                        "на его изображении (нет items[].proj и результата FreeCAD local_cuts.on_image)"
                                        % ", ".join(unproved))

    def _row_slots(self, lst, x0, x1, w, yt):
        n = len(lst)
        pitch = w + 4
        span = max(x1 - x0 + 40, n * pitch)
        cx = (x0 + x1) / 2
        if n == 1: return [(cx, yt)]
        return [(cx - span / 2 + pitch / 2 + i * (span - pitch) / (n - 1), yt) for i in range(n)]

    def _col_slots(self, lst, y0, y1, step, xt):
        hs = [(len(it["labels"]) - 1) * step + step + 3 for it in lst]
        tot = sum(hs)
        span = max(y1 - y0 - 10, tot)
        gapy = (span - tot) / max(1, len(lst) - 1) if len(lst) > 1 else 0
        ys = []; y = (y0 + y1) / 2 + span / 2
        for h_ in hs:
            y -= h_; ys.append(y); y -= gapy
        return [(xt, yy) for yy in ys]

    def _end(self, it, slot, horizontal, side=None):
        w = self._w
        if horizontal:
            if it["X"] <= slot[0]: return (slot[0] - w / 2, slot[1]), "right"
            return (slot[0] + w / 2, slot[1]), "left"
        return slot, ("right" if side == "r" else "left")

    def _uncross(self, lst, slots, horizontal=True, side=None):
        if horizontal:
            order = sorted(range(len(lst)), key=lambda i: lst[i]["X"])
            sl = sorted(slots, key=lambda s: s[0])
        else:
            order = sorted(range(len(lst)), key=lambda i: -lst[i]["Y"])
            sl = sorted(slots, key=lambda s: -s[1])
        tgt = {i: sl[j] for j, i in enumerate(order)}
        if self.cfg.get("_debug_no_uncross"):
            ks = sorted(tgt, key=lambda i: tgt[i][0] if horizontal else -tgt[i][1])
            vs = [tgt[k_] for k_ in ks][::-1]
            tgt = dict(zip(ks, vs))
        else:
            for _ in range(len(lst) ** 2 + 10):
                swapped = False
                for a in range(len(lst)):
                    for b in range(a + 1, len(lst)):
                        pa = (lst[a]["X"], lst[a]["Y"]); pb = (lst[b]["X"], lst[b]["Y"])
                        ea = self._end(lst[a], tgt[a], horizontal, side)[0]
                        eb = self._end(lst[b], tgt[b], horizontal, side)[0]
                        if segments_cross(pa, ea, pb, eb):
                            tgt[a], tgt[b] = tgt[b], tgt[a]; swapped = True
                if not swapped: break
        for i, it in enumerate(lst):
            it["end"], it["shelf"] = self._end(it, tgt[i], horizontal, side)
        return [((it["X"], it["Y"]), it["end"]) for it in lst]


def _inside(poly, p):
    x, y = p; ins = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]; x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1): ins = not ins
    return ins
