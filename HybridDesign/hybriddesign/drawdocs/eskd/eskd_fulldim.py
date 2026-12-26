# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Fully defined part drawing (GOST R 2.109-2023 pp. 5.4, 5.5, 5.10, 5.14): everything needed to make the part is on the paper, the electronic model is not referenced."""
import math
from .eskd_pdf import S, S2, num, FORMATS, _Probe, seg_hits_box, ContentRuleError, frame_of, field_of, block_size
from ..standards import current as standard

LINE_CLEAR = S / 2 + 0.25
LABEL_GAP = 0.8


def _grow(b, d):
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)

LETTERS = "АБВГДЕЖИКЛМНПРСТУФЦШЭЮЯ"
KIND_TEXT = {"outline": "Наружный контур", "boss": "Выступ", "step": "Уступ", "island": "Отдельный участок",
             "through": "Сквозное окно", "pocket": "Карман", "cavity": "Закрытая полость"}
DEF = {"table_start": 3, "digits": 3, "base": None, "kinds": None, "label_size": 2.5, "letter_size": 7,
       "sections": None, "section_letters": None, "hatch_step": None, "used_letters": None, "thread_class": "6H",
       "dashed_back": True, "prevalent_min": 2, "axis_offset": 6, "point_start": None, "extra_formats": ["A4", "A3", "A2", "A1"], "sheets_total": None,
       "bend_radii": []}
RH = 4.5
TS = 2.5


def _cfg(cfg):
    fc = dict(DEF)
    fc.update(cfg.get("full", {}) or {})

    from .eskd_pdf import hatch_material_of
    fc["_material"] = (cfg.get("hatch_material") or hatch_material_of((cfg.get("tb") or {}).get("material", ""))
                       or "metal")
    return fc


def _f(s):
    return float(str(s).replace(",", ".").replace("−", "-"))


def seg_points(s, step_deg=2.0):
    if s["type"] == "line":
        return [list(s["p"][0]), list(s["p"][1])]
    if s["type"] == "curve":
        return [list(p) for p in s["pts"]]
    if s["type"] == "circle":
        a0, sw = 0.0, 360.0
    else:
        a0, sw = s["a0"], s["sweep"]
    n = max(2, int(abs(sw) / step_deg) + 1)
    c, r = s["c"], s["r"]
    return [[c[0] + r * math.cos(math.radians(a0 + sw * i / n)), c[1] + r * math.sin(math.radians(a0 + sw * i / n))]
            for i in range(n + 1)]


def loop_points(segs, step_deg=2.0):
    pts = []
    for s in segs:
        q = seg_points(s, step_deg)
        pts += q if not pts else q[1:]
    return pts


def _p0(s):
    if s["type"] == "circle":
        return [s["c"][0] + s["r"], s["c"][1]]
    return s["p"][0]


def _rotate_to_lower_left(segs):
    if len(segs) == 1:
        return list(segs)
    k = min(range(len(segs)), key=lambda i: (round(_p0(segs[i])[1], 4), round(_p0(segs[i])[0], 4)))
    return segs[k:] + segs[:k]


def _sig(f):
    segs = f["segs"]
    o = _p0(segs[0])
    out = [f["kind"], f.get("open"), round(f["z0"], 3), round(f["z1"], 3)]
    for s in segs:
        rel = lambda p: (round(p[0] - o[0], 2), round(p[1] - o[1], 2))
        if s["type"] == "circle":
            out.append(("c", round(s["r"], 3)))
        elif s["type"] == "line":
            out.append(("l",) + rel(s["p"][0]) + rel(s["p"][1]))
        elif s["type"] == "arc":
            out.append(("a",) + rel(s["p"][0]) + rel(s["p"][1]) + rel(s["c"]) + (round(s["r"], 3), s["sweep"] > 0))
        else:
            out.append(("s", len(s["pts"])) + rel(s["p"][0]) + rel(s["p"][1]))
    return tuple(out)


def thread_designation(h, cls="6H"):
    th = h.get("thread")
    if not th:
        return None
    z = th["size"].replace(".", ",")
    if th.get("fine") and th.get("pitch"):
        z += "×" + num(th["pitch"], 3)
    z += "-" + (th.get("cls") or cls)
    if th.get("through") and (th.get("length") is None or th["length"] >= th["drill_depth"] - 1e-3):
        return z
    if th.get("length") is None:
        return None
    if th.get("through"):
        return "%s×%s" % (z, num(th["length"]))
    if abs(th["length"] - th["drill_depth"]) < 1e-3:
        return "%s×%s" % (z, num(th["length"]))
    return "%s×%s-%s" % (z, num(th["length"]), num(th["drill_depth"]))


_MODEL_CACHE = {}
_NOT_MODEL = ("sheet1", "_sheet_anno", "tb", "view_boxes", "obstacle_segs", "main_lines")


def contour_model(data, cfg):
    import copy
    import json
    try:
        key = (id(data), json.dumps({k: v for k, v in cfg.items() if k not in _NOT_MODEL}, sort_keys=True, default=str))
    except (TypeError, ValueError):
        return _contour_model(data, cfg)
    hit = _MODEL_CACHE.get(key)
    if hit is None or hit[0] is not data:
        if len(_MODEL_CACHE) > 16:
            _MODEL_CACHE.clear()
        hit = _MODEL_CACHE[key] = (data, _contour_model(data, cfg))
    return copy.deepcopy(hit[1])


def _contour_model(data, cfg):
    fc = _cfg(cfg)
    C = data.get("contours") or {}
    if not C or "error" in C:
        return {"error": (C or {}).get("error", "export has no contours (fc_export.py, job part 'full')")}
    nd = fc["digits"]
    bbm = data["views"]["main"]["bb"]
    base = list(fc["base"]) if fc["base"] else [bbm[0], bbm[1]]
    zb = C["zmin"]
    kinds = fc["kinds"] or list(KIND_TEXT)
    feats = [f for f in C["features"] if f["kind"] in kinds]
    groups = []
    for f in feats:
        f = dict(f); f["segs"] = _rotate_to_lower_left(f["segs"])
        sg = _sig(f)
        for g in groups:
            if g["sig"] == sg:
                g["items"].append(f); break
        else:
            groups.append({"sig": sg, "items": [f]})
    rows, crow, shifts, notes, curve_rows = [], [], [], [], []
    ps = fc["point_start"]
    if ps is None:
        ps, why = _point_start(data, cfg)
        if why:
            notes.append(why)
    n = ps - 1
    X = lambda v: num(v - base[0], nd)
    Y = lambda v: num(v - base[1], nd)
    Z = lambda v: num(v - zb, nd)
    for gi, g in enumerate(groups, 1):
        g["items"].sort(key=lambda f: (-round(_p0(f["segs"][0])[1], 3), round(_p0(f["segs"][0])[0], 3)))
        rep = g["items"][0]
        name = "К%d" % gi
        g["name"] = name
        first = n + 1
        g["points"] = []
        for s in rep["segs"]:
            n += 1
            p = _p0(s)
            r = {"pt": n, "contour": name, "type": s["type"], "X": X(p[0]), "Y": Y(p[1]), "R": "", "Xc": "", "Yc": "", "dir": ""}
            if s["type"] in ("arc", "circle"):
                r["R"] = num(s["r"], nd); r["Xc"] = X(s["c"][0]); r["Yc"] = Y(s["c"][1])
                r["dir"] = "+" if s["type"] == "circle" or s["sweep"] > 0 else "−"
            if s["type"] == "curve":
                r["R"] = "сплайн"
                xs = [q[0] for q in s["pts"]]; ys = [q[1] for q in s["pts"]]
                curve_rows.append({"contour": name, "pt": n, "bb_main": [min(xs), min(ys), max(xs), max(ys)]})
            rows.append(r)
            g["points"].append((n, p))
        op = rep.get("open")
        what = KIND_TEXT[rep["kind"]]
        if rep["kind"] in ("pocket", "boss") and op == "back":
            what += " с обратной стороны"
        if rep["kind"] == "through" and not (abs(rep["z0"] - C["zmin"]) < 1e-3 and abs(rep["z1"] - C["zmax"]) < 1e-3):
            what = "Сквозное окно в стенке"
        if rep["kind"] == "cavity":
            notes.append("контур %s — закрытая полость, механической обработкой не выполняется" % name)
        crow.append({"name": name, "pts": "%d–%d" % (first, n) if n > first else str(first), "what": what,
                     "n": len(g["items"]), "z0": Z(rep["z0"]), "z1": Z(rep["z1"]), "h": num(rep["z1"] - rep["z0"], nd),
                     "kind": rep["kind"], "open": op})
        o = _p0(rep["segs"][0])
        for j, f in enumerate(g["items"][1:], 2):
            q = _p0(f["segs"][0])
            shifts.append({"name": "%s.%d" % (name, j), "of": name, "dX": num(q[0] - o[0], nd), "dY": num(q[1] - o[1], nd)})
        if any(f.get("approx") for f in g["items"]):
            notes.append("контур %s построен с перемычками по стенке: часть стенки не параллельна направлению взгляда" % name)

    on_x = on_y = False
    for f in feats:
        for s in f["segs"]:
            if s["type"] == "line":
                (x0, y0), (x1, y1) = s["p"]
                if abs(x0 - base[0]) < 1e-3 and abs(x1 - base[0]) < 1e-3: on_x = True
                if abs(y0 - base[1]) < 1e-3 and abs(y1 - base[1]) < 1e-3: on_y = True
    if not (on_x and on_y):
        notes.append("начало координат X, Y не лежит на прямых кромках контура (%s): задайте cfg['full']['base']"
                     % ("нет кромки X = 0" if not on_x else "нет кромки Y = 0"))
    nt = fc["table_start"]
    for c in curve_rows:
        g = next(g for g in groups if g["name"] == c["contour"])
        c["pt_next"] = g["points"][(([q[0] for q in g["points"]].index(c["pt"])) + 1) % len(g["points"])][0]
    return {"base": base, "zbase": zb, "groups": groups, "rows": rows, "contours": crow, "shifts": shifts,
            "curve_rows": curve_rows,
            "notes": notes, "digits": nd, "tables": {"points": nt, "contours": nt + 1, "shifts": nt + 2 if shifts else None},
            "zmin": C["zmin"], "zmax": C["zmax"]}


def table_to_loops(model):
    by = {}
    for r in model["rows"]:
        by.setdefault(r["contour"], []).append(r)
    out = []
    shifts = {}
    for s in model["shifts"]:
        shifts.setdefault(s["of"], []).append((s["name"], _f(s["dX"]), _f(s["dY"])))
    for c in model["contours"]:
        rs = by.get(c["name"], [])
        segs = []
        for i, r in enumerate(rs):
            p = (_f(r["X"]), _f(r["Y"]))
            q = (_f(rs[(i + 1) % len(rs)]["X"]), _f(rs[(i + 1) % len(rs)]["Y"]))
            if r["R"] == "сплайн":
                segs.append({"type": "curve", "p": [p, q]})
            elif r["R"]:
                cx, cy, R = _f(r["Xc"]), _f(r["Yc"]), _f(r["R"])
                a0 = math.degrees(math.atan2(p[1] - cy, p[0] - cx)); a1 = math.degrees(math.atan2(q[1] - cy, q[0] - cx))
                ccw = r["dir"] == "+"
                sw = (a1 - a0) % 360 if ccw else -((a0 - a1) % 360)
                if len(rs) == 1 or abs(sw) < 1e-9:
                    sw = 360.0 if ccw else -360.0
                segs.append({"type": "arc", "p": [p, q], "c": [cx, cy], "r": R, "a0": a0, "a1": a1, "sweep": sw})
            else:
                segs.append({"type": "line", "p": [p, q]})
        base = {"name": c["name"], "kind": c["kind"], "open": c["open"], "z0": _f(c["z0"]), "z1": _f(c["z1"]), "segs": segs}
        out.append(base)
        for nm, dx, dy in shifts.get(c["name"], []):
            cp = {"name": nm, "kind": c["kind"], "open": c["open"], "z0": base["z0"], "z1": base["z1"], "segs": []}
            for s in segs:
                t = dict(s)
                t["p"] = [(s["p"][0][0] + dx, s["p"][0][1] + dy), (s["p"][1][0] + dx, s["p"][1][1] + dy)]
                if "c" in s: t["c"] = [s["c"][0] + dx, s["c"][1] + dy]
                cp["segs"].append(t)
            out.append(cp)
    return out


def _contours_near(model, bb):
    hit = []
    for g in model.get("groups", []):
        for f in g["items"]:
            b = f["bb"]
            if b[0] - 0.5 <= bb[2] and bb[0] <= b[2] + 0.5 and b[1] - 0.5 <= bb[3] and bb[1] <= b[3] + 0.5:
                if g["name"] not in hit: hit.append(g["name"])
    return hit


def blends_text(data, model, fc):
    tt, uns = [], []
    eb = data.get("edges_blends") or []
    if isinstance(eb, dict):
        return tt, [{"kind": "edges_blends", "text": "Скругления и фаски не экспортированы: " + eb.get("error", "")[:200]}]
    fil = {}
    cham = []
    for e in eb:
        faces = [f for f in e["faces"] if f.get("final")]
        if not faces:
            continue
        spl = [f for f in faces if f["surf"] in ("BSplineSurface", "BezierSurface", "OffsetSurface")]
        edge = [f for f in faces if f["orient"] == "edge" and f not in spl]

        expl = set(u.get("face") for u in (data.get("contours") or {}).get("unsupported", []) if u.get("explained_by_arc"))
        spl = [f for f in spl if f["final"] not in expl]
        if spl:
            bb = [min(f["bb_main"][0] for f in spl), min(f["bb_main"][1] for f in spl),
                  max(f["bb_main"][2] for f in spl), max(f["bb_main"][3] for f in spl)]
            zone = "X %s…%s, Y %s…%s" % (num(bb[0] - model["base"][0]), num(bb[2] - model["base"][0]),
                                          num(bb[1] - model["base"][1]), num(bb[3] - model["base"][1]))
            what = ("Скругление R" + num(e["r"])) if e["kind"] == "fillet" else ("Фаска " + num(e["size"]))
            uns.append({"kind": "blend_spline", "feature": e["feature"], "bb_main": bb, "faces": [f["final"] for f in spl],
                        "z": [min(f["z"][0] for f in spl), max(f["z"][1] for f in spl)],
                        "text": "%s (%s) построено в модели сплайновыми поверхностями %s в зоне %s главного вида: "
                                "его форма по модели на бумаге однозначно не определяется; размер взят из параметра "
                                "элемента, совпадение формы с ним не проверено" % (
                                    what, e.get("label") or e["feature"], ", ".join(f["final"] for f in spl), zone),
                        "tt": "%s в зоне %s главного вида%s." % (
                                    what, zone, (" выполнить радиусом %s мм" % num(e["r"])) if e["kind"] == "fillet" else "")})
        if not edge:
            continue
        bb = [min(f["bb_main"][0] for f in edge), min(f["bb_main"][1] for f in edge),
              max(f["bb_main"][2] for f in edge), max(f["bb_main"][3] for f in edge)]
        n_e = e["n_edges"] if len(edge) == len([f for f in faces if f not in spl]) else len(edge)
        if e["kind"] == "fillet":
            if any(abs(e["r"] - br) < 1e-3 for br in fc.get("bend_radii") or []):
                continue
            fil.setdefault(round(e["r"], 3), []).append((n_e, bb, e))
        else:
            cham.append((n_e, bb, e))
    if fil:
        tot = {r: sum(x[0] for x in v) for r, v in fil.items()}
        prev = max(tot, key=lambda r: tot[r])
        if tot[prev] >= fc["prevalent_min"] or len(tot) == 1:
            tt.append("Неуказанные радиусы %s мм." % num(prev))
        else:
            prev = None
        for r, v in sorted(fil.items()):
            if r == prev:
                continue
            for n_e, bb, e in v:
                near = _contours_near(model, bb)
                tt.append("Скругление R%s рёбер по контуру %s (%d)." % (num(r), ", ".join(near) or "детали", n_e))
    for n_e, bb, e in cham:
        near = _contours_near(model, bb)
        sz = num(e["size"]) + ("×" + num(e["size2"]) if e.get("size2") else "×45°" if not e.get("angle") else "×%s°" % num(e["angle"]))
        tt.append("Фаска %s рёбер по контуру %s (%d)." % (sz, ", ".join(near) or "детали", n_e))
    return tt, uns


def unsupported(data, model):
    out = []
    C = data.get("contours") or {}
    bx, by = model["base"]
    seen = set()
    for u in C.get("unsupported", []):
        if u.get("explained_by_arc"):
            continue
        b = u["bb_main"]
        key = (u["kind"], tuple(round(x, 2) for x in b))
        if key in seen:
            continue
        seen.add(key)
        zone = "X %s…%s, Y %s…%s, Z %s…%s" % (num(b[0] - bx), num(b[2] - bx), num(b[1] - by), num(b[3] - by),
                                            num(u["z"][0] - model["zbase"]), num(u["z"][1] - model["zbase"]))
        if u["kind"] == "surface":
            txt = "Поверхность %s (%s) в зоне %s на чертеже однозначно не определяется" % (u.get("face", ""), u["type"], zone)
        elif u["kind"] == "contour_curve":
            txt = "Участок контура (%s) в зоне %s — сплайн, на чертеже однозначно не определяется" % (u["type"], zone)
        else:
            txt = "Стенка в зоне %s не параллельна направлению взгляда главного вида, контур в таблице задан с перемычкой" % zone
        if u["kind"] == "contour_curve":
            pts = [c for c in model.get("curve_rows", []) if c["bb_main"][0] >= b[0] - 0.01 and c["bb_main"][2] <= b[2] + 0.01
                   and c["bb_main"][1] >= b[1] - 0.01 and c["bb_main"][3] <= b[3] + 0.01]
            if pts:
                txt += " (%s)" % "; ".join("контур %s, точки %d–%d" % (c["contour"], c["pt"], c["pt_next"]) for c in pts)
        d = dict(u); d["text"] = txt; d["tt"] = None
        out.append(d)
    return out


def _cover(items):
    bl = [u for u in items if u["kind"] == "blend_spline"]
    for u in items:
        if u["kind"] in ("surface", "contour_curve"):
            b = u["bb_main"]
            for v in bl:
                c = v["bb_main"]
                if b[0] >= c[0] - 0.5 and b[2] <= c[2] + 0.5 and b[1] >= c[1] - 0.5 and b[3] <= c[3] + 0.5:
                    u["covered_by"] = v["feature"]
                    u["text"] += "; относится к элементу %s" % v["feature"]
    return items


def _seg_box(p, q, b):
    for i in range(11):
        x = p[0] + (q[0] - p[0]) * i / 10.0; y = p[1] + (q[1] - p[1]) * i / 10.0
        if b[0] <= x <= b[2] and b[1] <= y <= b[3]: return True
    return False


def _cross(a, b, c, d, eps=1e-6):
    r = (b[0] - a[0], b[1] - a[1]); q = (d[0] - c[0], d[1] - c[1])
    den = r[0] * q[1] - r[1] * q[0]
    if abs(den) < 1e-12:
        return False
    w = (c[0] - a[0], c[1] - a[1])
    t = (w[0] * q[1] - w[1] * q[0]) / den
    u = (w[0] * r[1] - w[1] * r[0]) / den
    return eps < t < 1 - eps and eps < u < 1 - eps


def _back_contours(model, views, cfg, fc, k, report):
    back = []
    if fc["dashed_back"] and not cfg.get("hidden_main"):
        for g in model["groups"]:
            if g["items"][0].get("open") != "back":
                continue
            for f in g["items"]:
                for s_ in f["segs"]:
                    back.append([list(p) for p in seg_points(s_, 5)])
    if not back:
        return []
    vm = views.get("main", {}) if isinstance(views, dict) else {}
    if cfg.get("hidden", "auto") == "all" or not vm:
        return back
    from . import eskd_draw
    vis = [pl for key in ("vh", "vo") for pl in vm.get(key, [])]
    keep, _t, st = eskd_draw.declutter_lines(vis, back, [], eskd_draw.MIN_GAP / k, 1.0 / k)
    report["back_contours"] = {"in": len(back), "drawn": len(keep), "removed_mm": round(st["hidden_removed_len"] * k, 1)}
    return keep


def back_contour_lines(data, views, cfg, k):
    model = contour_model(data, cfg)
    if "error" in model:
        return []
    return _back_contours(model, views, cfg, _cfg(cfg), k, {})


def label_findings(drawn, img_segs, hole_segs):
    on, cross, through, crowd = [], [], 0, []
    for nn, P, box, lead in drawn:
        g = _grow(box, LINE_CLEAR)
        if img_segs.hits(g) + hole_segs.hits(g):
            on.append(nn)
        if lead:
            bb = (min(lead[0][0], lead[1][0]), min(lead[0][1], lead[1][1]),
                  max(lead[0][0], lead[1][0]), max(lead[0][1], lead[1][1]))
            through += sum(1 for p_, q_ in img_segs.near(bb) if _cross(lead[0], lead[1], p_, q_))
    leads = [(nn, lead) for nn, _P, _b, lead in drawn if lead]
    for i, (n1, l1) in enumerate(leads):
        for n2, l2 in leads[i + 1:]:
            if _cross(l1[0], l1[1], l2[0], l2[1]):
                cross.append((n1, n2))
    boxes = sorted((b, nn) for nn, _P, b, _l in drawn)
    for i, (a, na) in enumerate(boxes):
        ga = _grow(a, LABEL_GAP / 2)
        for b, nb in boxes[i + 1:]:
            if b[0] > ga[2] + LABEL_GAP / 2:
                break
            gb = _grow(b, LABEL_GAP / 2)
            if gb[0] < ga[2] and ga[0] < gb[2] and gb[1] < ga[3] and ga[1] < gb[3]:
                crowd.append((na, nb))
    return {"labels": len(drawn), "on_lines": on, "crossing": cross, "through": through, "crowded": crowd}


class Block:
    def __init__(self, w, h, draw, name):
        self.w, self.h, self.draw, self.name = w, h, draw, name


FLOW = "flow"
MIN_ROWS = 3


class TableFlow:
    def __init__(self, title, cols, heads, rows, paras, hdr, nh, tw, i0=0):
        self.title, self.cols, self.heads, self.rows, self.paras = title, cols, heads, rows, paras
        self.hdr, self.nh, self.tw, self.i0 = hdr, nh, tw, i0
        self.W = sum(cols)
        m = title.split(" — ", 1)
        self.nt, self.tname = int(m[0].split()[-1]), (m[1] if len(m) > 1 else "")
        self.name = title if i0 == 0 else "Продолжение таблицы %d" % self.nt

    @property
    def left(self):
        return len(self.rows) - self.i0

    @property
    def w(self):
        return max(self.W, self.tw) if self.i0 == 0 else self.W

    def height(self, n, last):
        return self.hdr + RH * n + (self.nh if last else 0)

    @property
    def h(self):
        return self.height(self.left, True)

    def rows_in(self, h):
        n = int((h - self.hdr + 1e-9) // RH)
        if n >= self.left and self.height(self.left, True) <= h + 1e-9:
            return self.left
        n = min(n, self.left - MIN_ROWS)
        return n if n >= MIN_ROWS else 0

    def rest(self, n):
        return TableFlow(self.title, self.cols, self.heads, self.rows, self.paras, self.hdr, self.nh, self.tw,
                         self.i0 + n)

    def part(self, n):
        from .eskd_draw import draw_table
        ch = self.rows[self.i0:self.i0 + n]
        first, last = self.i0 == 0, self.i0 + n >= len(self.rows)
        W, tw, nt, name, cols, heads, paras = self.W, self.tw, self.nt, self.tname, self.cols, self.heads, self.paras

        def draw(sh, x, ytop):
            draw_table(sh, x, ytop, nt, name, cols, heads, ch, TS, RH, paras if last else None,
                       align="center", cont=not first, title_maxw=max(W, tw))
        return Block(max(W, tw) if first else W, self.height(n, last), draw, self.name)


def _table_blocks(title, cols, heads, rows, note=None, cont_title=None, max_h=None, star_cols=()):
    from .eskd_draw import draw_table, _ProbeSheet
    W = sum(cols)
    m = title.split(" — ", 1)
    nt, name = int(m[0].split()[-1]), (m[1] if len(m) > 1 else "")
    paras = [p_[len("Примечание — "):] if p_.startswith("Примечание — ") else p_ for p_ in (note or [])]
    probe = _ProbeSheet()
    hdr = -draw_table(probe, 0, 0, nt, name, cols, heads, [], TS, RH, None, draw=False)
    nh = (-draw_table(probe, 0, 0, nt, name, cols, heads, [], TS, RH, paras, draw=False) - hdr) if paras else 0
    if star_cols:
        rows = [[(str(v) + "*") if (i in star_cols and str(v) not in ("", "—")) else v for i, v in enumerate(r)] for r in rows]
    from .eskd_pdf import _Probe
    tw = _Probe().twidth("Таблица", 3.5) + 7 * 0.45 * 3.5 + _Probe().twidth(" %d — %s" % (nt, name), 3.5) + 2
    if max_h == FLOW:
        return [TableFlow(title, cols, heads, rows, paras, hdr, nh, tw)]
    per = None
    if max_h:
        per = max(3, int((max_h - hdr - nh) // RH))
    chunks = [rows[i:i + per] for i in range(0, len(rows), per)] if per else [rows]
    chunks = chunks or [[]]
    out = []
    for ci, ch in enumerate(chunks):
        last = ci == len(chunks) - 1
        h = hdr + RH * len(ch) + (nh if last else 0)
        ttl = title if ci == 0 else (cont_title or "Продолжение таблицы %d" % nt)

        def draw(sh, x, ytop, ch=ch, ci=ci, last=last):
            draw_table(sh, x, ytop, nt, name, cols, heads, ch, TS, RH, paras if last else None,
                       align="center", cont=ci > 0, title_maxw=max(W, tw))
        out.append(Block(max(W, tw) if ci == 0 else W, h, draw, ttl))
    return out


def _wrap(lines, width, size=TS):
    p = _Probe()
    out = []
    for s in lines:
        out += p.wrap(s, width, size)
    return out


def hatch(sh, polys, step, ang=45.0, t=None, material="metal"):
    if t is None:
        t = sh.thin() if hasattr(sh, "thin") else S2
    n = _hatch1(sh, polys, step, ang, t)
    if material == "nonmetal":
        n += _hatch1(sh, polys, step, ang + 90.0, t)
    return n


def _hatch1(sh, polys, step, ang, t):
    a = math.radians(ang)
    ca, sa = math.cos(a), math.sin(a)
    rp = [[(x * ca + y * sa, -x * sa + y * ca) for x, y in P] for P in polys if len(P) > 2]
    if not rp:
        return 0
    ys = [p[1] for P in rp for p in P]
    from .eskd_pdf import hatch_lines
    hatch_lines(min(ys), max(ys), step, "сечения на листе %s" % (getattr(sh, "tb", {}).get("designation") or "чертежа"))
    y = min(ys) + step / 2
    n = 0
    while y < max(ys):
        xs = []
        for P in rp:
            for i in range(len(P)):
                (x1, y1), (x2, y2) = P[i - 1], P[i]
                if (y1 > y) != (y2 > y):
                    xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            u0, u1 = xs[i], xs[i + 1]
            sh.line(u0 * ca - y * sa, u0 * sa + y * ca, u1 * ca - y * sa, u1 * sa + y * ca, t)
            n += 1
        y += step
    return n


def _point_start(data, cfg):
    try:
        from .eskd_draw import PartDrawing
        nums = [x for g in PartDrawing(data, cfg).hole_groups() for x in (g.get("nums") or [])]
        return (max(nums) + 1 if nums else 1), None
    except Exception as e:
        return 1, "номера точек контура начаты с 1: номера отверстий из eskd_draw не получены (%s) — проверьте, "                   "что они не совпадают" % e


def _used_letters(data, cfg):
    if _cfg(cfg)["used_letters"] is not None:
        return set(_cfg(cfg)["used_letters"])
    try:
        from .eskd_draw import PartDrawing
        return set(g["letter"] for g in PartDrawing(data, cfg).hole_groups() if g.get("letter"))
    except Exception:
        return set()


def _section_letters(data, cfg):
    fc = _cfg(cfg)
    secs = data.get("sections") or {}
    drawn = set(x.get("name") for x in (cfg.get("sections") or []) if isinstance(x, dict))
    names = [n for n in secs if (fc["sections"] is None or n in fc["sections"]) and "error" not in secs[n]
             and n not in drawn]
    used = _used_letters(data, cfg)
    given = fc["section_letters"] or {}
    out = {}
    free = [c for c in LETTERS if c not in used and c not in given.values()]
    for n in names:
        out[n] = given.get(n) or free.pop(0)
    return out


def _section_block(sec, letter, k, fc, sheet_ref, holes=()):
    bb = sec["bb"]
    w = (bb[2] - bb[0]) * k
    h = (bb[3] - bb[1]) * k
    lab = "%s–%s" % (letter, letter)
    title_h = fc["letter_size"] + 6

    def draw(sh, x, ytop):
        ox = x - bb[0] * k
        oy = ytop - title_h - h - bb[1] * k
        tr = lambda pts: [(ox + p[0] * k, oy + p[1] * k) for p in pts]
        polys = [tr(P) for P in sec["hatch"]]
        area = sum(abs(0.5 * sum(P[i - 1][0] * P[i][1] - P[i][0] * P[i - 1][1] for i in range(len(P)))) for P in polys)
        short = min(w, h)
        step = fc["hatch_step"] or max(1.5, min(4.0, short / 6.0))
        hatch(sh, polys, step, material=fc.get("_material", "metal"))
        for P in sec["vh"]:
            sh.poly(tr(P), S, arcs=True)

        from . import eskd_draw
        eskd_draw.draw_section_holes(sh, eskd_draw.section_hole_marks(holes, sec, fc.get("h7") or (6.0,)), tr, k)
        txt = lab + (" (%s)" % sheet_ref if sheet_ref else "")
        sh.text(x + w / 2, ytop - fc["letter_size"] - 1, txt, fc["letter_size"], "center")
        return area
    b = Block(max(w, 30), h + title_h + 4, draw, lab)
    b.section = True
    return b


def _section_segs(sec, org, k, frame_main):
    tr = sec.get("trace") and sec["trace"].get("main") if isinstance(sec, dict) else None
    if not tr:
        return []
    (x0, y0), (x1, y1) = tr
    X0, Y0 = org[0] + x0 * k, org[1] + y0 * k
    X1, Y1 = org[0] + x1 * k, org[1] + y1 * k
    L = math.hypot(X1 - X0, Y1 - Y0) or 1
    dx, dy = (X1 - X0) / L, (Y1 - Y0) / L
    n = sec["plane"][1]
    r, u, t = frame_main
    vx, vy = -sum(a * b for a, b in zip(n, r)), -sum(a * b for a, b in zip(n, u))
    vl = math.hypot(vx, vy) or 1
    vx, vy = vx / vl, vy / vl
    out = []
    for (X, Y, sgn) in ((X0, Y0, -1), (X1, Y1, 1)):
        a = (X + sgn * dx * 2, Y + sgn * dy * 2)
        b = (X + sgn * dx * 12, Y + sgn * dy * 12)
        tip = (X + sgn * dx * 9.5, Y + sgn * dy * 9.5)
        out += [(a, b), ((tip[0] - vx * 8, tip[1] - vy * 8), tip)]
    return out


def _section_line(sh, sec, letter, org, k, fc, frame_main, ref, avoid=None, grid=None):
    tr = sec.get("trace") and sec["trace"].get("main")
    if not tr:
        return False
    (x0, y0), (x1, y1) = tr
    X0, Y0 = org[0] + x0 * k, org[1] + y0 * k
    X1, Y1 = org[0] + x1 * k, org[1] + y1 * k
    L = math.hypot(X1 - X0, Y1 - Y0) or 1
    dx, dy = (X1 - X0) / L, (Y1 - Y0) / L
    n = sec["plane"][1]
    r, u, t = frame_main
    vx, vy = -sum(a * b for a, b in zip(n, r)), -sum(a * b for a, b in zip(n, u))
    vl = math.hypot(vx, vy) or 1
    vx, vy = vx / vl, vy / vl
    ang = math.degrees(math.atan2(vy, vx))
    for (X, Y, sgn) in ((X0, Y0, -1), (X1, Y1, 1)):
        a = (X + sgn * dx * 2, Y + sgn * dy * 2)
        b = (X + sgn * dx * 12, Y + sgn * dy * 12)
        sh.line(a[0], a[1], b[0], b[1], S * 1.4)
        tip = (X + sgn * dx * 9.5, Y + sgn * dy * 9.5)
        tail = (tip[0] - vx * 8, tip[1] - vy * 8)
        sh.line(tail[0], tail[1], tip[0], tip[1], S2)
        sh.arrow(tip[0], tip[1], ang, 4.0, 1.3)
        if hasattr(sh, "anno"):
            sh.anno().setdefault("cut_segs", []).extend([(a, b), (tail, tip)])
            sh.anno().setdefault("cut_ends", []).append({"stroke": (a, b), "tail": tail, "tip": tip, "head": 4.0})
        txt = letter + (" (%s)" % ref if ref else "")
        tw = sh.twidth(txt, fc["letter_size"])

        lx = tail[0] + sgn * dx * (tw / 2 + 2.0) - vx * 1.0
        ly = tail[1] + sgn * dy * (fc["letter_size"] / 2 + 1.0) - vy * 1.0
        if hasattr(sh, "letter_spot"):
            lx, ly = sh.letter_spot(txt, fc["letter_size"], b, (sgn * dx, sgn * dy), tail, (vx, vy), avoid, grid,
                                    own=[(a, b), (tail, tip)], first=(lx, ly))
        sh.text(lx, ly - fc["letter_size"] / 2, txt, fc["letter_size"], "center")
    return True


def _cut(free, r):
    nf = []
    for f in free:
        if r[0] >= f[2] or r[2] <= f[0] or r[1] >= f[3] or r[3] <= f[1]:
            nf.append(f); continue
        if r[0] > f[0]: nf.append((f[0], f[1], r[0], f[3]))
        if r[2] < f[2]: nf.append((r[2], f[1], f[2], f[3]))
        if r[1] > f[1]: nf.append((f[0], f[1], f[2], r[1]))
        if r[3] < f[3]: nf.append((f[0], r[3], f[2], f[3]))
    nf = [f for f in nf if f[2] - f[0] > 1e-6 and f[3] - f[1] > 1e-6]
    return [f for i, f in enumerate(nf) if not any(
        j != i and g[0] <= f[0] + 1e-9 and g[1] <= f[1] + 1e-9 and g[2] >= f[2] - 1e-9 and g[3] >= f[3] - 1e-9
        and (g != f or j < i) for j, g in enumerate(nf))]


def _is_table(b):
    return not getattr(b, "section", False)


def _pack(blocks, area, gap=5, obstacles=(), allow=None, low=False, keep_out=()):
    free = [tuple(area)]
    for o in obstacles:
        free = _cut(free, o)
    free_t = free
    for o in keep_out:
        free_t = _cut(free_t, o)
    placed, rest = [], []

    def put(b, x, y):
        nonlocal free, free_t
        placed.append((b, x, y))
        r = (x - gap, y - b.h - gap, x + b.w + gap, y + gap)
        free, free_t = _cut(free, r), _cut(free_t, r)

    def ok(f, w, h, at_top=True):
        y1 = f[3] if at_top else f[1] + h
        return (w <= f[2] - f[0] + 1e-9 and h <= f[3] - f[1] + 1e-9
                and (allow is None or allow((f[0], y1 - h, f[0] + w, y1))))
    for b in blocks:
        if isinstance(b, TableFlow):
            cur = b
            while cur.left > 0:
                cand = []
                for f in free_t:
                    if not ok(f, cur.w, cur.height(min(MIN_ROWS, cur.left), cur.left <= MIN_ROWS)):
                        continue
                    n = cur.rows_in(f[3] - f[1])
                    if n > 0 and ok(f, cur.w, cur.height(n, n >= cur.left)):
                        cand.append((f, n))
                if not cand:
                    break

                whole = [c for c in cand if c[1] >= cur.left]
                nmax = max(n for f, n in cand)
                pool = whole or [c for c in cand if c[1] >= 0.6 * nmax]
                f, n = min(pool, key=lambda c: (-c[0][3], c[0][0]))
                put(cur.part(n), f[0], f[3])
                cur = cur.rest(n)
            if cur.left > 0:
                rest.append(cur)
            continue
        best = None
        for f in (free_t if _is_table(b) else free):
            if ok(f, b.w, b.h, not low):
                key = (f[1], f[0]) if low else (-f[3], f[0])
                if best is None or key < best[0]:
                    best = (key, f)
        if best is None:
            rest.append(b); continue
        put(b, best[1][0], (best[1][1] + b.h) if low else best[1][3])
    return placed, rest


def _pack_any(items, area, obstacles=(), allow=None, keep_out=()):
    pl, rest = _pack(items, area, obstacles=obstacles, allow=allow, keep_out=keep_out)
    if rest:
        alt = [b for b in items if not isinstance(b, TableFlow)] + [b for b in items if isinstance(b, TableFlow)]
        if alt != list(items):
            pl2, rest2 = _pack(alt, area, obstacles=obstacles, allow=allow, low=True, keep_out=keep_out)
            if not rest2:
                return pl2, rest2
    return pl, rest


class Unplaceable(ContentRuleError):
    def __init__(self, names, fmt):
        self.names = list(names)
        super().__init__("вариант full: %s не помещается ни на одном формате дополнительного листа (наибольший — %s, "
                         "ГОСТ 2.301): нужен больший формат (options.layout / full.extra_formats) или меньший масштаб"
                         % (", ".join("«%s»" % n for n in self.names), fmt.replace("A", "А")))


def _further(rest, fc):
    out = []
    while rest:
        fmt, land = _format_for(rest, fc)
        pl, rest2 = _pack_any(rest, _sheet_area(fmt, land))
        if not pl:
            raise Unplaceable([getattr(b, "name", "?") for b in rest], fmt)
        out.append((fmt, land, pl))
        rest = rest2
    return out


def _area_format(a):
    return next((f for f in FORMATS if all(abs(x - y) < 0.5 for x, y in zip(a, field_of(frame_of(f))))), None)


def _plan_key(first_fmt, later, placed_first):
    fo = list(FORMATS)
    fmts = ([first_fmt] if first_fmt else []) + [f for f, _l, _p in later]
    area = sum(FORMATS[f][0] * FORMATS[f][1] for f in fmts)
    return (max([fo.index(f) for f in fmts] or [0]), len(fmts), area,
            -sum(1 for b, _x, _y in placed_first if not _is_table(b)))


def _plan(items, fc, first=None):
    if first is None:
        return _further(list(items), fc)
    area, obs, keep = first
    secs = [b for b in items if not isinstance(b, TableFlow) and not _is_table(b)]
    orders = [secs + [b for b in items if b not in secs], list(items)]
    best, refused = None, None
    for order in (orders if orders[0] != orders[1] else orders[:1]):
        pl, rest = _pack_any(order, area, obstacles=obs, keep_out=keep)
        try:
            later = _further(rest, fc)
        except Unplaceable as e:
            refused = refused or e
            continue
        key = _plan_key(_area_format(area), later, pl)
        if best is None or key < best[0]:
            best = (key, [(None, None, pl)] + later)
    if best is None:
        raise refused
    return best[1]


def _first_sheet(cfg):
    s1 = cfg.get("sheet1")
    if s1:
        ix0, iy0, ix1, iy1 = s1["images"]
        a = tuple(s1["area"])

        keep_out = [(a[0], a[1], ix0, a[3]), (ix0, iy0, ix1, a[3])]
        return a, [tuple(o) for o in s1.get("obstacles") or []] + [tuple(o) for o in cfg.get("_sheet_anno") or []], keep_out
    fa = cfg.get("free_area")
    return (tuple(fa), [], ()) if fa else None


def _sheet_area(fmt, land):
    W, H = FORMATS[fmt]
    if land: W, H = max(W, H), min(W, H)
    else: W, H = min(W, H), max(W, H)

    x0, y0, x1, y1 = standard().frame(W, H)
    return (x0 + 5, y0 + block_size("text2")[1] + 5, x1 - 5, y1 - standard().head - 5)


def _format_for(blocks, fc):
    for fmt in fc["extra_formats"]:
        for land in ((False,) if fmt == "A4" else (True,)):
            pl, rest = _pack_any(blocks, _sheet_area(fmt, land))
            if not rest:
                return fmt, land
    return fc["extra_formats"][-1], True


def _defer(doc, fn):
    pend = doc.__dict__.setdefault("_fulldim_pending", [])
    pend.append(fn)
    if doc.__dict__.get("_fulldim_wrapped"):
        return
    orig_new, orig_save = doc.new, doc.save

    def flush():
        while pend:
            pend.pop(0)(orig_new)

    def new(*a, **kw):
        flush()
        return orig_new(*a, **kw)

    def save(*a, **kw):
        flush()
        return orig_save(*a, **kw)
    doc.new, doc.save = new, save
    doc._fulldim_wrapped = True


def _blocks(data, cfg, model, k, letters, refs, max_h):
    fc = _cfg(cfg)
    T = model["tables"]
    star = bool(cfg.get("after_coating"))
    rows = [[r["pt"], r["X"], r["Y"], r["R"], r["Xc"], r["Yc"], r["dir"]] for r in model["rows"]]
    note1 = ["Участок контура от точки до следующей точки того же контура (после последней — до первой) — "
             "отрезок; при заполненной графе R — дуга радиуса R с центром Xц, Yц, обход «+» против часовой стрелки, "
             "«−» по часовой стрелке на главном виде."]
    bl = _table_blocks("Таблица %d — Координаты точек контура" % T["points"], [12, 16, 16, 12, 16, 16, 12],
                       ["Точка", "X", "Y", "R", "Xц", "Yц", "Обход"], rows, note1, max_h=max_h,
                       star_cols=(1, 2, 3, 4, 5) if star else ())
    crow = [[c["name"], c["pts"], c["what"], c["n"], c["z0"], c["z1"], c["h"]] for c in model["contours"]]
    note2 = ["Z — от плоскости детали, наиболее удалённой от наблюдателя на главном виде. Сечение детали "
             "плоскостью, параллельной главному виду, на уровне Z ограничено контурами, для которых Z низа < Z < "
             "Z верха (материал — внутри чётного числа контуров не находится: правило чётности). Глубина — для карманов и окон, "
             "высота — для выступов и уступов."]
    bl += _table_blocks("Таблица %d — Контуры" % T["contours"], [14, 16, 46, 9, 14, 14, 27],
                        ["Контур", "Точки", "Элемент", "Кол.", "Z низа", "Z верха", "Глубина, высота"], crow, note2,
                        max_h=max_h, star_cols=(4, 5, 6) if star else ())
    if model["shifts"]:
        srow = [[s["name"], s["of"], s["dX"], s["dY"]] for s in model["shifts"]]
        bl += _table_blocks("Таблица %d — Смещения одинаковых контуров" % T["shifts"], [16, 16, 18, 18],
                            ["Контур", "Как", "ΔX", "ΔY"], srow,
                            ["Контур получен смещением контура графы «Как» на ΔX, ΔY."], max_h=max_h,
                            star_cols=(2, 3) if star else ())
    secs = data.get("sections") or {}
    for nm, L in letters.items():
        bl.append(_section_block(secs[nm], L, k, fc, refs.get(nm), holes=data.get("holes") or []))
    return bl


def _tt_of(data, model, fc):
    tt, uns = blends_text(data, model, fc)
    T = model["tables"]
    tt.insert(0, "Координаты точек контуров — по таблице %d, контуры, уровни Z и глубины — по таблице %d%s; "
                 "X, Y — от осей, показанных на главном виде." % (T["points"], T["contours"],
                                                                  (", смещения одинаковых контуров — по таблице %d" % T["shifts"]) if T["shifts"] else ""))
    return tt, uns


def tt_needed(data, cfg):
    model = contour_model(data, cfg)
    if "error" in model:
        return []
    return _tt_of(data, model, _cfg(cfg))[0]


def extra_sheets_needed(data, cfg, k):
    return len(extra_sheet_formats(data, cfg, k) or [])


def extra_sheet_formats(data, cfg, k):
    fc = _cfg(cfg)
    model = contour_model(data, cfg)
    if "error" in model:
        return []
    letters = _section_letters(data, cfg)
    first = _first_sheet(cfg)
    try:
        plan = _plan(_blocks(data, cfg, model, k, letters, {}, FLOW), fc, first)
    except Unplaceable:
        return None
    return [f for f, _l, _p in (plan[1:] if first is not None else plan)]


def add_full_definition(sheet, data, views, origins, k, cfg, report):
    fc = _cfg(cfg)
    report.setdefault("tt", []); report.setdefault("unsupported", []); report.setdefault("notes", [])
    model = contour_model(data, cfg)
    if "error" in model:
        report["notes"].append("полное определение невозможно: " + model["error"][:300])
        return {"error": model["error"]}
    report["full_model"] = model
    report["notes"] += model["notes"]
    org = origins["main"]
    bx, by = model["base"]
    frame_main = data["frames"]["main"]

    OX, OY = org[0] + bx * k, org[1] + by * k
    sh = sheet

    sh.anno().setdefault("coord_markers", []).append({"view": "main", "origin": (OX, OY), "sx": 1, "sy": 1,
                                                      "letters": ("X", "Y")})

    e = fc["axis_offset"]

    LX = LY = 16.0
    for sd_ in (data.get("sections") or {}).values():
        tr_ = (sd_.get("trace") or {}).get("main") if isinstance(sd_, dict) else None
        if not tr_: continue
        P0, P1 = [(org[0] + q[0] * k, org[1] + q[1] * k) for q in tr_]
        if abs(P1[0] - P0[0]) >= abs(P1[1] - P0[1]):
            ys_ = (P0[1] + P1[1]) / 2
            if OY < ys_ < OY + LY + 8: LY = max(5.0, ys_ - OY - 8.0)
        else:
            xs_ = (P0[0] + P1[0]) / 2
            if OX < xs_ < OX + LX + 8: LX = max(5.0, xs_ - OX - 8.0)

    an0_ = sh.anno()
    segs0_ = [(tuple(b_["tip"]), ((b_["frame"][0] + b_["frame"][2]) / 2, (b_["frame"][1] + b_["frame"][3]) / 2))
              for b_ in an0_.get("bases", [])]
    segs0_ += [l_["seg"] for l_ in an0_.get("leaders", []) if l_.get("seg")]
    segs0_ += [l_["shelf"] for l_ in an0_.get("leaders", []) if l_.get("shelf")]
    segs0_ += [tuple(map(tuple, q_)) for d_ in an0_.get("dims", []) for q_ in d_.get("segs", [])]
    boxes0_ = [b_ for k_, b_ in an0_.get("boxes", [])] + [d_["box"] for d_ in an0_.get("dims", [])]
    boxes0_ += [l_["box"] for l_ in an0_.get("leaders", []) if l_.get("box")]

    def _letter_free(b_):
        g_ = _grow(b_, LINE_CLEAR)
        if any(seg_hits_box(p_, q_, g_) for p_, q_ in segs0_):
            return False
        return not any(c_[0] < g_[2] and g_[0] < c_[2] and c_[1] < g_[3] and g_[1] < c_[3] for c_ in boxes0_)
    wX_ = sh.twidth("X", 3.5); wY_ = sh.twidth("Y", 3.5)
    while LX > 5.0 and not _letter_free((OX + LX + 1.5, OY - e - 1.75, OX + LX + 1.5 + wX_, OY - e + 1.75)):
        LX -= 1.0
    while LY > 5.0 and not _letter_free((OX - e - wY_ / 2, OY + LY + 1.5, OX - e + wY_ / 2, OY + LY + 5.0)):
        LY -= 1.0
    sh.line(OX, OY - 1, OX, OY - e - 2, S2)
    sh.circle(OX, OY - e, 0.6, S2, fill=0)
    sh.line(OX, OY - e, OX + LX, OY - e, S2); sh.arrow(OX + LX, OY - e, 0, 3.5, 1.0)
    sh.text(OX + LX + 1.5, OY - e - 1.75, "X", 3.5)
    sh.line(OX - 1, OY, OX - e - 2, OY, S2)
    sh.circle(OX - e, OY, 0.6, S2, fill=0)
    sh.line(OX - e, OY, OX - e, OY + LY, S2); sh.arrow(OX - e, OY + LY, 90, 3.5, 1.0)
    sh.text(OX - e, OY + LY + 1.5, "Y", 3.5, "center")

    sh.anno()["boxes"].append(("axis_letter", (OX + LX + 1.5, OY - e - 1.75, OX + LX + 1.5 + wX_, OY - e + 1.75)))
    sh.anno()["boxes"].append(("axis_letter", (OX - e - wY_ / 2, OY + LY + 1.5, OX - e + wY_ / 2, OY + LY + 5.0)))

    labels = []
    back = []

    from .eskd_pdf import SegGrid
    LS = fc["label_size"]
    vm_ = views.get("main", {}) if isinstance(views, dict) else {}

    main_pl_ = cfg.get("main_lines")
    if main_pl_ is None:
        main_pl_ = [pl for key in ("vh", "vo") for pl in vm_.get(key, [])]
    back_keep = _back_contours(model, views, cfg, fc, k, report)
    img_segs = SegGrid([((org[0] + pl[i][0] * k, org[1] + pl[i][1] * k), (org[0] + pl[i + 1][0] * k, org[1] + pl[i + 1][1] * k))
                        for pl in list(main_pl_) + list(back_keep) for i in range(len(pl) - 1)], cell=3.0)
    jobs = []
    for g in model["groups"]:
        rep = g["items"][0]
        pts = loop_points(rep["segs"], 10)
        cx = sum(p[0] for p in pts) / len(pts); cy = sum(p[1] for p in pts) / len(pts)
        outward = rep["kind"] in ("outline", "boss", "step", "island")
        for nn, p in g["points"]:
            dx, dy = p[0] - cx, p[1] - cy
            L = math.hypot(dx, dy) or 1
            sgn = 1 if outward else -1
            jobs.append((nn, (org[0] + p[0] * k, org[1] + p[1] * k), math.atan2(sgn * dy / L, sgn * dx / L)))
    dots = [P for nn, P, a0 in jobs]
    for P in dots:
        sh.circle(P[0], P[1], 0.35, S2, fill=0)

    for p_, q_ in (((OX, OY - 1), (OX, OY - e - 2)), ((OX, OY - e), (OX + LX, OY - e)),
                   ((OX - 1, OY), (OX - e - 2, OY)), ((OX - e, OY), (OX - e, OY + LY))):
        img_segs.add(p_, q_)
    placed_boxes = [(OX + LX + 1.5, OY - e - 1.75, OX + LX + 1.5 + sh.twidth("X", 3.5), OY - e + 1.75),
                    (OX - e - 1.5, OY + LY + 1.5, OX - e + 1.5, OY + LY + 5.0)]

    an_ = sh.anno()

    taken = [_grow(b_, 0.5) for k_, b_ in an_.get("boxes", [])] + [d_["box"] for d_ in an_.get("dims", [])] +         [l_["box"] for l_ in an_.get("leaders", []) if l_.get("box")]
    placed_boxes += taken
    for d_ in an_.get("dims", []):
        for p_, q_ in d_.get("segs", []): img_segs.add(p_, q_)
    hole_segs = SegGrid([tuple(map(tuple, sg_)) for sg_ in cfg.get("obstacle_segs") or []], cell=3.0)
    for l_ in an_.get("leaders", []):
        if l_.get("seg"): img_segs.add(*l_["seg"])
        if l_.get("shelf"): img_segs.add(*l_["shelf"])
    for p_, q_ in segs0_[:len(an0_.get("bases", []))]:
        img_segs.add(p_, q_)

    secs_ = data.get("sections") or {}
    for nm_ in _section_letters(data, cfg):
        for p_, q_ in _section_segs(secs_.get(nm_), org, k, frame_main):
            img_segs.add(p_, q_)

    def place_all(order):
        boxes_ = list(placed_boxes); out_, left_ = {}, []
        leads_ = SegGrid([], cell=3.0)

        def free(box):
            if any(b[0] < box[2] and box[0] < b[2] and b[1] < box[3] and box[1] < b[3] for b in boxes_): return False
            if leads_.hits(_grow(box, LINE_CLEAR)): return False
            return not any(box[0] - 0.4 < q[0] < box[2] + 0.4 and box[1] - 0.4 < q[1] < box[3] + 0.4 for q in dots)
        for ji in order:
            nn, P, a0 = jobs[ji]
            w2 = sh.twidth(str(nn), LS) / 2
            best = None
            for leader, radii in ((False, (2.2, 3.0, 4.0)), (True, (6.0, 8.5, 12.0, 16.0, 21.0, 27.0))):
                for R in radii:
                    for da in ((0, 30, -30, 60, -60, 90, -90, 120, -120, 150, -150, 180) if R < 16 else range(-180, 180, 15)):
                        a = a0 + math.radians(da)
                        X, Y = P[0] + R * math.cos(a), P[1] + R * math.sin(a)

                        box = _grow((X - w2, Y - LS / 2, X + w2, Y + LS / 2), LABEL_GAP / 2)
                        if not free(box): continue
                        if not leader:
                            d_own = math.hypot(X - P[0], Y - P[1])
                            if any(q is not P and math.hypot(X - q[0], Y - q[1]) < d_own + 1.0 for q in dots): continue

                        gb = _grow(box, LINE_CLEAR)
                        cost = img_segs.hits(gb) * 40 + hole_segs.hits(gb) * 40 + abs(da) / 180.0 + R * 0.1
                        if leader:
                            ux_, uy_ = X - P[0], Y - P[1]; Lr_ = math.hypot(ux_, uy_) or 1.0
                            t_ = max(0.0, 1.0 - (max(w2, LS / 2) + 0.3) / Lr_)

                            if any(_seg_box(P, (P[0] + ux_ * t_, P[1] + uy_ * t_), _grow(q, S2 / 2 + 0.25)) for q in boxes_
                                   if not (q[0] <= P[0] <= q[2] and q[1] <= P[1] <= q[3])): continue

                            s0_ = (P[0] + ux_ / Lr_ * 0.35, P[1] + uy_ / Lr_ * 0.35); s1_ = (P[0] + ux_ * t_, P[1] + uy_ * t_)
                            if any(_cross(s0_, s1_, a_, b_) for a_, b_ in leads_.near(
                                    (min(s0_[0], s1_[0]), min(s0_[1], s1_[1]), max(s0_[0], s1_[0]), max(s0_[1], s1_[1])))):
                                continue

                            cost += 3 + 40 * sum(1 for a_, b_ in img_segs.near(
                                (min(s0_[0], s1_[0]), min(s0_[1], s1_[1]), max(s0_[0], s1_[0]), max(s0_[1], s1_[1])))
                                if _cross(s0_, s1_, a_, b_))
                        if best is None or cost < best[0]: best = (cost, X, Y, box, leader)
                if best is not None and best[0] < 3: break
            if best is None:
                left_.append(ji)
                X, Y = P[0] + 2.2 * math.cos(a0), P[1] + 2.2 * math.sin(a0)
                best = (0, X, Y, (X - w2, Y - LS / 2, X + w2, Y + LS / 2), False)
            out_[ji] = best[1:] + (w2,)
            boxes_.append(best[3])
            if best[4]:
                X_, Y_ = best[1], best[2]; ux_, uy_ = X_ - P[0], Y_ - P[1]; Lr_ = math.hypot(ux_, uy_) or 1.0
                t_ = max(0.0, 1.0 - (max(w2, LS / 2) + 0.3) / Lr_)
                leads_.add((P[0] + ux_ / Lr_ * 0.35, P[1] + uy_ / Lr_ * 0.35), (P[0] + ux_ * t_, P[1] + uy_ * t_))
        return out_, left_
    order = list(range(len(jobs)))
    if fc.get("_debug_fixed_labels"):
        res = {ji: (P[0] + 2.2 * math.cos(a0), P[1] + 2.2 * math.sin(a0), None, False, sh.twidth(str(nn), LS) / 2)
               for ji, (nn, P, a0) in enumerate(jobs)}
        left = []
    else:
        res, left = place_all(order)
    if left:
        res2, left2 = place_all(left + [x for x in order if x not in left])
        if len(left2) < len(left): res, left = res2, left2
    for ji in left:
        report.setdefault("label_unplaced", []).append(jobs[ji][0])
    drawn_ = []
    for ji, (nn, P, a0) in enumerate(jobs):
        X, Y, box, leader, w2 = res[ji]
        lead_ = None
        if leader:
            ux, uy = X - P[0], Y - P[1]; Lr = math.hypot(ux, uy) or 1.0
            t_ = max(0.0, 1.0 - (max(w2, LS / 2) + 0.3) / Lr)
            lead_ = ((P[0] + ux / Lr * 0.35, P[1] + uy / Lr * 0.35), (P[0] + ux * t_, P[1] + uy * t_))
            sh.line(lead_[0][0], lead_[0][1], lead_[1][0], lead_[1][1], S2)
        sh.text(X, Y - LS / 2, str(nn), LS, "center")
        labels.append((X - w2, Y - LS / 2, X + w2, Y + LS / 2))
        sh.anno()["boxes"].append(("point_no", labels[-1]))
        drawn_.append((nn, P, labels[-1], lead_))
    lc_ = label_findings(drawn_, img_segs, hole_segs)
    if any(lc_[k_] for k_ in ("on_lines", "crossing", "through", "crowded")):
        report["label_check"] = lc_
    for g in model["groups"]:
        for j, f in enumerate(g["items"][1:], 2):
            p = _p0(f["segs"][0])
            sh.text(org[0] + p[0] * k + 1, org[1] + p[1] * k + 1, "%s.%d" % (g["name"], j), fc["label_size"])
    for pl in back_keep:
        sh.poly([(org[0] + x * k, org[1] + y * k) for x, y in pl], S2, dash=[2.5, 1.2], arcs=True)
    over = sum(1 for a in labels if any(b[0] < a[2] and a[0] < b[2] and b[1] < a[3] and a[1] < b[3] for b in taken))
    labels.sort()
    for i, a in enumerate(labels):
        for b in labels[i + 1:]:
            if b[0] > a[2]:
                break
            if b[1] < a[3] and a[1] < b[3]:
                over += 1; break
    if over:
        report["notes"].append("%d из %d номеров точек на главном виде перекрываются: для этих зон нужен выносной "
                               "элемент или больший масштаб" % (over, len(labels)))
    report["label_overlaps"] = over

    report["hole_designations"] = {}
    for i, h in enumerate(data.get("holes", [])):
        t = thread_designation(h, fc["thread_class"])
        if t:
            report["hole_designations"][i] = t
        elif h.get("thread") and h["thread"].get("length") is None:
            report["notes"].append("отверстие %d: резьба %s определена по диаметру сверла (правило 2.1), длина резьбы "
                                   "в модели не задана — обозначение по ГОСТ 2.318 неполное" % (i, h["thread"]["size"]))

    tt, uns = _tt_of(data, model, fc)
    report["tt"] += tt
    allu = _cover(unsupported(data, model) + uns)
    report["unsupported"] += allu
    if any(u.get("tt") is None and not u.get("covered_by") for u in allu):
        report["notes"].append("на чертеже остались элементы без однозначного определения (report['unsupported'] "
                               "без 'tt'): нужно решение разработчика")

    letters = _section_letters(data, cfg)
    if cfg.get("sheet1"):
        a_ = sheet.anno() if hasattr(sheet, "anno") else {"dims": [], "leaders": [], "boxes": []}
        occ = [b_ for _k, b_ in a_.get("boxes", [])] + [d_["box"] for d_ in a_.get("dims", [])]
        for d_ in a_.get("dims", []):
            occ += [(min(p_[0], q_[0]), min(p_[1], q_[1]), max(p_[0], q_[0]), max(p_[1], q_[1])) for p_, q_ in d_["segs"]]
        for l_ in a_.get("leaders", []):
            (p_, q_) = l_["seg"]
            occ += [(min(p_[0], q_[0]), min(p_[1], q_[1]), max(p_[0], q_[0]), max(p_[1], q_[1])), l_["box"]]
        cfg = dict(cfg, _sheet_anno=[_grow(b_, 3) for b_ in occ])
    first = _first_sheet(cfg)
    this_no = sheet.sheet_no

    plan = _plan(_blocks(data, cfg, model, k, letters, {}, FLOW), fc, first)
    off = 0 if first is not None else 1
    where = {b.name: this_no + i + off for i, (_f, _l, pl) in enumerate(plan) for b, x, y in pl}
    refs_line, refs_sec = {}, {}
    for nm, L in letters.items():
        no = where.get("%s–%s" % (L, L))
        if no is not None and no != this_no:
            refs_line[nm] = str(no); refs_sec[nm] = str(this_no)

    blocks = _blocks(data, cfg, model, k, letters, refs_sec, FLOW)
    plan = _plan(blocks, fc, first)
    placed = plan[0][2] if first is not None else []
    for b, x, y in placed:
        b.draw(sh, x, y)
    later = plan[1:] if first is not None else plan
    rest = [b for _f, _l, pl in later for b, x, y in pl]
    if rest and not placed:
        report["notes"].append("для таблиц и разрезов нужно свободное место на листе (cfg['free_area']); "
                               "размещены на дополнительных листах формы 2а")
    report["need_area"] = (max([b.w for b in blocks] or [0]), sum(b.h + 5 for b in blocks))
    secs = data.get("sections") or {}
    vboxes = cfg.get("view_boxes") or {}
    if not vboxes:
        for vn, o in origins.items():
            if vn in views:
                bb = views[vn]["bb"]
                vboxes[vn] = (o[0] + bb[0] * k, o[1] + bb[1] * k, o[0] + bb[2] * k, o[1] + bb[3] * k)
    try:
        from .eskd_draw import label_obstacles
        avoid, grid = label_obstacles(sh, vboxes)
    except Exception:
        from .eskd_pdf import ImageBox
        avoid, grid = [ImageBox(b) for b in vboxes.values()], None
    avoid = avoid + labels
    for nm, L in letters.items():
        if not _section_line(sh, secs[nm], L, org, k, fc, frame_main, refs_line.get(nm), avoid, grid):
            report["notes"].append("разрез %s: секущая плоскость параллельна главному виду, линия сечения не показана" % L)
    lc = (sh.anno().get("label_conflicts") or []) if hasattr(sh, "anno") else []
    if lc:
        report.setdefault("warnings", []).append("буквы линий сечения задевают изображение / знаки / линии: %s — "
                                                 "сдвинуть вручную" % ", ".join("%s (%d)" % (c[0], c[3]) for c in lc))
    res = {"placed": [b.name for b, x, y in placed], "extra": [b.name for b in rest], "letters": letters,
           "points": len(model["rows"]), "contours": len(model["contours"]), "letter_conflicts": lc,
           "hatch_material": fc["_material"]}
    if rest:
        tb = dict(cfg.get("tb") or getattr(sheet, "tb", {}) or {})
        tb["graphic"] = True
        total = fc["sheets_total"] or max(sheet.sheets, this_no + len(later))
        if not fc["sheets_total"] and sheet.sheets < total:
            report["notes"].append("в основной надписи листа %d указано «Листов %d», а с дополнительными листами их %d: "
                                   "передайте число листов до создания листа (extra_sheets_needed)" % (this_no, sheet.sheets, total))
        doc = sheet.doc

        def emit(new, later=later, tb=tb, total=total):
            no = this_no
            for fmt, land, pl in later:
                no += 1
                s2 = new(fmt, land, "text2", tb, no, total)
                for b, x, y in pl:
                    b.draw(s2, x, y)
                res.setdefault("extra_sheets", []).append((no, fmt, [b.name for b, x, y in pl]))
        _defer(doc, emit)
    report["fulldim"] = res
    return res
