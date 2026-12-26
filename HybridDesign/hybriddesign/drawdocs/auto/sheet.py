# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The sheet of a round or a milled part, finished: planned, placed, drawn, looked at as printed and measured against the solid."""
import math

from .. import fits, progress
from ..eskd import eskd_pdf
from ..eskd.eskd_draw import draw_tt_column, tt_height, tt_order
from ..eskd.eskd_pdf import Doc, hatch_material_of, num, scale_text
from ..standards import current as standard
from . import chains, check, edit, keep, layout, marks, measure, own, place, plan

THICK = eskd_pdf.S
MANY = 10
HALF = 0.5
LAST = 2.0

NEED = ("section", "title", "thick", "region", "holes", "radial", "circle", "dia", "width", "rib", "radius", "depth", "angle", "offset", "len", "size", "chamfer")
NAMES = {"main": "главный вид", "left": "вид слева", "right": "вид справа", "cut": "сечение", "front": "главный вид", "top": "вид сверху",
         "bottom": "вид снизу", "back": "вид сзади", "cutx": "разрез", "cuty": "разрез"}


def _line(sh, line, x, y, w):
    if line[0] == "L":
        sh.poly([(x + line[1], y + line[2]), (x + line[3], y + line[4])], w)
    elif line[0] == "A":
        cx, cy, r, a, sweep = line[1:]
        if abs(sweep) > 359.99:
            sh.circle(x + cx, y + cy, r, w)
        else:
            sh.arc(x + cx, y + cy, r, a, sweep, w)
    else:
        sh.poly([(x + px, y + py) for px, py in line[1]], w, arcs=True)


def _ring(sh, x, y, r, angles, w, part=False):
    angles = sorted(angles)
    if part:
        tail = math.degrees(4.0 / r)
        for a, sweep in ((angles[0] - tail, tail), (angles[-1], tail)):
            sh.arc(x, y, r, a, sweep, w)
    for a, b in zip(angles, angles[1:] + ([] if part else [angles[0] + 360])):
        span = math.radians(b - a) * r
        n = max(1, round(span / 13.5))
        step = (b - a) / n
        gap, dot = math.degrees(1.5 / r), math.degrees(0.5 / r)
        dash = step - 2 * gap - dot
        if dash * math.radians(1) * r < 2:
            sh.arc(x, y, r, a, b - a, w)
            continue
        for i in range(n):
            t = a + step * i
            sh.arc(x, y, r, t, dash / 2, w)
            sh.arc(x, y, r, t + dash / 2 + gap, dot, w)
            sh.arc(x, y, r, t + step - dash / 2, dash / 2, w)


def _view(sh, b, x, y, material):
    c, detail = sh.c, getattr(b, "detail", None)
    thin, name = sh.thin(), b.view + (":" + detail["letter"] if detail else "")
    c.begin("view", view=name, at=[round(x, 3), round(y, 3)], scale=b.k)
    bare = [(q[0] - 0.7, q[1] - 0.7, q[2] + 0.7, q[3] + 0.7) for _i, m in b.marks for q in m["boxes"]]
    if b.hatch:
        size = max(p[1] for loop in b.hatch for p in loop) - min(p[1] for loop in b.hatch for p in loop)
        step = 1.5 if size < 40 else 2.0 if size < 120 else 3.0
        kind = standard().hatching(material)
        for angle in (45.0, 135.0) if kind == "nonmetal" else (45.0,):
            for s in marks.hatching(b.hatch, step, angle, bare):
                sh.line(s[0] + x, s[1] + y, s[2] + x, s[3] + y, thin)
    for line in b.thin:
        _line(sh, line, x, y, thin)
    for a in (piece for axis in b.axes for piece in marks.broken(axis, bare)):
        sh.chain_line(a[0] + x, a[1] + y, a[2] + x, a[3] + y, thin)
    for r, angles, *more in b.rings:
        cx, cy, part = more or (0.0, 0.0, False)
        _ring(sh, x + cx, y + cy, r, angles, thin, part)
    for line in b.lines:
        _line(sh, line, x, y, THICK)
    c.end()
    drawn, shown, zero = set(), [], _zero(b, x, y)
    for item, mark in b.marks:
        mark = marks.moved(mark, x, y)
        c.begin("mark", id=item["id"], view=name)
        marks.draw(sh, mark, drawn)
        c.end()
        if item["kind"] != "own":
            shown.append((item.get("item", item), mark, zero, b.k))
    return shown


def _zero(b, x, y):
    detail = getattr(b, "detail", None)
    turn = [detail["turn"], *detail["c"]] if detail and detail.get("turn") else []
    return [x - detail["box"][0] * b.k, y - detail["box"][1] * b.k, *turn] if detail else [x, y]


def _axonometry(sh, view, scale):
    x, y = view["at"]
    sh.c.begin("view", view="iso", at=[round(x, 3), round(y, 3)], scale=view["scale"][0] / view["scale"][1])
    for line in view["lines"]:
        _line(sh, line, x, y, THICK)
    if view["scale"] != scale:
        words, box = "(%s)" % scale_text(view["scale"]), view["box"]
        marks.draw(sh, marks.title(words, (box[0] + box[2]) / 2, box[3] + 4), set())
    sh.c.end()


def _title(cfg, title, scale):
    tb = dict(title, scale=scale_text(scale))
    m = cfg.get("mass_kg")
    if m is not None:
        g = m * 1000
        tb["mass"] = "%s г" % num(g, 1 if g < 10 else 0) if m < 0.1 else num(m, 3 if m < 1 else 2)
    return tb


def _choose(part, plans, notes, cfg, skip):
    scale = cfg.get("max_scale") if cfg.get("max_scale") == cfg.get("min_scale") else None
    iso, asked = cfg.get("iso") is not False, list(cfg["formats"])
    others = [f for f in place.FORMAT_COST if f not in asked]
    words = "%s %s" % ("формат" if len(asked) == 1 else "форматы", ", ".join(asked))
    for formats, k, what in ((asked, scale, None), (others, scale, "масштаб %s не помещается на %s: взят формат %s"),
                             (asked, None, "масштаб %s не помещается ни на один формат: взят %s"),
                             (others, None, "деталь не помещается на %s: взят формат %s")):
        if what and not scale and (formats is asked or "масштаб" in what):
            continue
        if part.get("kind") == "milled":
            chosen = layout.choose(part, plans, notes, formats, k, iso, skip)
        else:
            chosen = place.choose(part, plans[0]["items"], notes, formats, k, iso, skip)
        if chosen is None:
            continue
        chosen.setdefault("said", plans[0])
        said = []
        if what:
            own = "" if not scale else "%s:1" % num(scale) if scale >= 1 else "1:%s" % num(1 / scale)
            taken = scale_text(chosen["scale"])
            said.append(what % ((own, words, chosen["format"]) if formats is others and k else (own, taken) if formats is asked
                                else (words, chosen["format"])))
        if cfg.get("iso") and not chosen["iso"]:
            said.append("для аксонометрического вида на листе нет места")
        return chosen, said
    return None


def _squeezed(part, said, notes, cfg):
    how, iso = layout if part.get("kind") == "milled" else place, cfg.get("iso") is not False
    order = sorted(said["items"], key=lambda i: (i["kind"] != "said", not i.get("whole"), NEED.index(i["kind"]) if i["kind"] in NEED else 0,
                                                 -i["r"] if i["kind"] == "dia" else 0))
    first = sum(i["kind"] in ("said", *NEED[:3]) or bool(i.get("whole")) for i in order)

    def made(n, fmt, sc):
        own = {id(i) for i in order[:n]}
        return how.one(part, dict(said, items=[i for i in said["items"] if id(i) in own]), notes, fmt, sc, iso)

    def roomy(fmt, sc):
        (x0, y0, x1, y1), _busy = place.field(fmt, notes)
        wide, high = how.span(part, said, sc[0] / sc[1])
        return wide < HALF * (x1 - x0) and high < HALF * (y1 - y0)
    asked = cfg.get("max_scale") if cfg.get("max_scale") == cfg.get("min_scale") else None
    cost = place.FORMAT_COST.get
    formats = [f for f in place.FORMAT_COST if cost(f) >= max(map(cost, cfg["formats"]))]
    tries = [(f, sc) for f in formats for sc in place.scales(asked)] if asked else []
    tries += [(f, sc) for f in formats for sc in place.scales() if roomy(f, sc)]
    best = next((c for c in (made(first, *t) for t in tries) if c), None)
    if best is None:
        raise ValueError("the views do not fit any format")
    low, high, n = first, len(order) + 1, len(order)
    while high - low > max(1, len(order) // 25) and not (low > first and progress.late(LAST)):
        found = made(n, best["format"], best["scale"])
        if found:
            low, best = n, found
        else:
            high = n
        n = (low + high) // 2
    return best, order[low:]


def _without(said, lost):
    if not lost:
        return said
    words = [i["words"] for i in lost if i.get("words")]
    some = ", ".join("«%s»" % w for w in words[:MANY]) + (" и другие" if len(words) > MANY else "")
    gone = {id(i) for i in lost}
    return dict(said, items=[i for i in said["items"] if id(i) not in gone], lost=len(lost), faults=[
        "на листе нет места ещё для %d размеров и надписей, поставьте их сами или на другом виде: %s" % (len(lost), some)] + said["faults"])


def _plans(part):
    return [chains.plan(part, names) for names in part["sets"]] if part.get("kind") == "milled" else [plan.plan(part)]


def _column(said, cfg):
    return [t for _g, t, _s in tt_order(cfg["tr"], said["tt"], rank_dims=True)]


def _over_all(said):
    whole = [i for i in said["items"] if i.get("whole") and i["kind"] in ("size", "len")]
    across = sorted((i for i in said["items"] if i["kind"] == "dia"), key=lambda i: -i["r"])[:1]
    items = [i for i in said["items"] if i["kind"] in ("section", "title", "thick") or i in whole or i in across]
    return dict(said, items=items, tt=[], notes=[], warnings=[], faults=["размеры не проставлены: это черновик, на нём только виды и габариты"])


def draft(part, cfg, title, author=""):
    said = _over_all(_plans(part)[0])
    if part.get("begun"):
        said["items"] = [i for i in said["items"] if i["kind"] != "thick"]
    chosen, warnings = _choose(part, [said], 0, cfg, set()) or (_squeezed(part, said, 0, cfg)[0], [])
    report, doc, _bad = _drawn(part, cfg, title, author, said, [], chosen, warnings)
    return dict(report, errors=said["faults"], release_ok=False), doc


def _wear(rows):
    for item, words in rows:
        item["words"] = words


def draw(part, cfg, title, author="", edits=None, was=None):
    plans = _plans(part)
    worn = edit.worn(part, plans, edits, was)
    plain = [(item, item["words"]) for item, _words in worn]
    probe = eskd_pdf._Probe()
    notes = max(tt_height(probe, tt) if tt else 0 for tt in (_column(said, cfg) for said in plans))

    best, skip, kind = None, set(), part.get("kind") or "turned"
    for _n in range(3):
        _wear(worn)
        found, lost = _choose(part, plans, notes, cfg, skip), None
        if found is None and best is None:
            chosen, lost = _squeezed(part, plans[0], notes, cfg)
            found = chosen, []
        _wear(plain)
        if found is None:
            break
        if lost is not None:
            chosen["said"] = _without(plans[0], lost)
        chosen, warnings = found
        said = chosen["said"]
        for item in said["items"]:
            item["words"] = fits.bare(item["words"])
        report, doc, bad = _drawn(part, cfg, title, author, said, _column(said, cfg), chosen, warnings)
        report["layout"] = dict(keep.packed(chosen, kind, notes, warnings), printed=report["print"])
        if best is None or bad < best[0]:
            best = (bad, report, doc)
        if not bad or said.get("lost") or progress.late():
            break
        skip.add((chosen["format"], chosen["scale"], chosen["narrow"]))
    return best[1:]


def again(part, cfg, title, author, data, edits=None):
    chosen = keep.unpacked(data)
    tt = _column(chosen["said"], cfg)
    if tt and tt_height(eskd_pdf._Probe(), tt) > data["notes"] + 0.5:
        return None
    before = _crowded(chosen) if edits else []
    changed = edit.apply(chosen, edits) if edits else None
    report, doc, _bad = _drawn(part, cfg, title, author, chosen["said"], tt, chosen, data["warnings"],
                               changed and dict(changed, before=before + data["printed"], own=list((edits.get("own") or {}).values())))
    return dict(report, layout=data), doc


class _Bare(eskd_pdf.Sheet):
    def __init__(self, fmt):
        self.doc, self.fmt, self.std = Doc(), fmt, standard()
        self.c = self.doc.c

    def on_page(self, box, s):
        pass


def picture(rows, fmt):
    sh = _Bare(fmt)
    for mark in rows:
        marks.draw(sh, mark)
    sh.c.showPage()
    return sh.c.pages[0]["marks"]


def _crowded(chosen):
    name = lambda b: "выносной элемент " + b.detail["letter"] if getattr(b, "detail", None) else NAMES[b.view.rstrip("0123456789")]
    return ["%s: %s" % (name(b), f) for b in chosen["blocks"] for f in b.faults()]


def _measured(part, said, shown, page, chosen, changed):
    check_of = (measure if part.get("kind") == "milled" else check).check
    if not changed or not changed["hidden"]:
        return check_of(part, said, shown, page), []
    gone = {id(item) for _n, item, _m in changed["hidden"]}
    found = check_of(part, dict(said, items=[i for i in said["items"] if id(i) not in gone]), shown, page)
    zero = {n: s for n, s in enumerate(_zero(b, *at) for b, at in zip(chosen["blocks"], chosen["at"]))}
    whole = check_of(part, said, shown + [(item, marks.moved(m, *chosen["at"][n]), zero[n], chosen["blocks"][n].k) for n, item, m in changed["hidden"]], page)
    lost = {k: [x for x in found[k] if x not in whole[k]] for k in ("findings", "absent", "left")}
    told = ["«%s» убрано вручную" % item["words"] for _n, item, _m in changed["hidden"]]
    told += ["без убранного вручную %s" % f for f in lost["findings"] + lost["absent"]]
    told += ["без убранного вручную поверхность %s осталась без размера" % name for name in lost["left"][:MANY]]
    return dict(found, **{k: [x for x in found[k] if x not in lost[k]] for k in lost}), told


def _drawn(part, cfg, title, author, said, tt, chosen, warnings, changed=None):
    doc = Doc(None, ("%s %s" % (title.get("designation", ""), title.get("name", ""))).strip(), author)
    doc.lenient = True
    tb = _title(cfg, title, chosen["scale"])
    fmt = chosen["format"]
    sh = doc.new(fmt, fmt != "A4", "drawing", tb, 1, 1)
    typed = len(doc.warnings)
    grade = (title.get("material") or "").split("\n")
    if len(grade) == 2:
        sh.material_bar(grade)
    material = hatch_material_of(title.get("material") or "") or "metal"
    shown = []
    for b, (x, y) in zip(chosen["blocks"], chosen["at"]):
        shown += _view(sh, b, x, y, material)
    if chosen["iso"]:
        _axonometry(sh, chosen["iso"], chosen["scale"])
    if tt:
        draw_tt_column(sh, sh.x1 - standard().block("drawing")[0], sh.y0 + standard().block("drawing")[1] + 5, tt)
    things = [t for t in (changed or {}).get("own") or () if not t.get("waits")]
    if cfg.get("ra"):
        standard().roughness(sh, txt=cfg["ra"], bracket=any(t["kind"] == "rough" for t in things))
    doc.save()
    found, by_hand = _measured(part, said, shown, doc.sheets[0], chosen, changed)
    strange = {part["faces"][i]["name"] for i in part["rest"]}
    found["left"] = [name for name in found["left"] if name not in strange]
    errors = found["findings"] + found["absent"] + ["поверхность %s осталась без размера" % name for name in found["left"][:MANY]]
    if len(found["left"]) > MANY:
        errors.append("и ещё %d поверхностей остались без размера" % (len(found["left"]) - MANY))
    if said.get("lost"):
        errors = said["faults"] + found["findings"] + ["без них нельзя сделать %d отверстий, пазов и поверхностей" % len(found["absent"] + found["left"])]
    if strange:
        errors.append("без размеров, поставьте их сами: %s" % part["strange"])
    if not said.get("lost"):
        errors += said["faults"]
    crowded, printed = _crowded(chosen), [str(w) for w in doc.warnings]
    if changed:
        by_hand += [w for w in crowded + printed if w not in changed["before"]]
        by_hand += ["«%s» стоит на своём месте: там, куда размер был перенесён, на этом листе нет бумаги" % words for words in changed["back"]]
        by_hand += ["допуску у «%s» здесь нет места: обновите лист, и размеры встанут заново" % words for words in changed["tight"]]
        by_hand += found["hints"]
        by_hand += ["«%s» не поставлено: того, к чему это относится, на этом листе нет" % words for words in changed["away"]]
        by_hand += own.Own(chosen, part).check(things, cfg.get("ra"))
        if changed["lost"]:
            by_hand.append("правок вручную, для которых на этом листе больше нет размера: %d" % len(changed["lost"]))
        crowded, printed = ([w for w in rows if w in changed["before"]] for rows in (crowded, printed))
    errors += crowded
    errors, by_hand = ([fits.readable(w) for w in rows] for rows in (errors, by_hand))
    report = {"format": fmt, "formats": list(doc.formats), "scale": scale_text(chosen["scale"]), "pages": doc.pages,
              "errors": errors, "warnings": by_hand + said["warnings"] + warnings, "notes": said["notes"], "tt": tt, "print": printed,
              "completeness": {"left": found["left"]}, "oracle": {"checked": found["checked"]}, "release_ok": not errors and not printed,
              "iso": bool(chosen["iso"]), "inner": found["inner"], "anew": bool(changed and changed["cramped"])}
    return report, doc, len(found["findings"] + found["absent"]) + len(crowded) + len(printed) - (0 if changed else typed)
