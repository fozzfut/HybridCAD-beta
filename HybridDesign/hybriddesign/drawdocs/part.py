# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The drawing of one part, as work without a window and without a document."""
import math
import re
import time
import traceback

import FreeCAD as App
import Part

from . import coils, progress, standards, threads

V = App.Vector

SIDES = {"front": ((1, 0, 0), (0, 0, 1), (0, -1, 0)), "back": ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
         "right": ((0, 1, 0), (0, 0, 1), (1, 0, 0)), "left": ((0, -1, 0), (0, 0, 1), (-1, 0, 0)),
         "top": ((1, 0, 0), (0, 1, 0), (0, 0, 1)), "bottom": ((1, 0, 0), (0, -1, 0), (0, 0, -1))}
FORMATS = ("A4", "A3", "A2", "A1")
SEARCH_S = 30
DRAFT = 40
GENERAL = 150
RECORD = 6


def _unit(v):
    v = V(v)
    v.normalize()
    return v


def turned_axis(shape):
    from hybriddesign.drawdocs.auto import turned
    line = turned.axis_line(shape)
    return line and line[0]


def _axes(shape):
    normals = []
    for f in shape.Faces:
        if isinstance(f.Surface, Part.Plane):
            n = _unit(f.Surface.Axis)
            for row in normals:
                if abs(row[0].dot(n)) > 1 - 1e-9:
                    row[1] += f.Area
                    break
            else:
                normals.append([n, f.Area])
    own = [V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)]
    if not normals:
        return own
    normals.sort(key=lambda row: -row[1])
    first = normals[0][0]
    if any(abs(first.dot(a)) > 1 - 1e-9 for a in own):
        return own
    second = next((n for n, _area in normals if abs(n.dot(first)) < 1e-6), None)
    if second is None:
        second = _unit(first.cross(V(0, 0, 1) if abs(first.z) < 0.9 else V(1, 0, 0)))
    return [second, _unit(first.cross(second)), first]


def _lengths(shape, frame):
    from hybriddesign.drawdocs.eskd import fc_export
    d = fc_export.project(shape, frame, 0.2, True)

    def total(keys):
        return sum(math.dist(p, q) for k in keys for line in d.get(k, ()) for p, q in zip(line, line[1:]))
    return total(("vh", "vo")), total(("hh", "ho"))


def main_frame(shape, side="auto", turn=0, stacks=None):
    if side != "auto":
        frame = tuple(V(*x) for x in (SIDES[side] if isinstance(side, str) else side))
    else:
        frame = _best_frame(shape, stacks)
    for _k in range(int(turn) % 4):
        r, u, t = frame
        frame = (u, -r, t)
    return frame


def _best_frame(shape, stacks):
    from hybriddesign.drawdocs.eskd import fc_export
    axis = turned_axis(shape)
    stacks = fc_export.hole_stacks(shape) if stacks is None else stacks
    if axis is not None:
        s = shape.BoundBox
        length = abs(V(s.XLength, s.YLength, s.ZLength).dot(V(abs(axis.x), abs(axis.y), abs(axis.z))))
        across = max(x for x in (s.XLength, s.YLength, s.ZLength) if x > 0)
        if length > 0.5 * across:
            side = _unit(axis.cross(V(0, 0, 1))) if abs(axis.z) < 0.9 else V(0, -1, 0)
            looks = [side, axis.cross(side), -side, side.cross(axis)]
            best = max(looks, key=lambda t: round(_lengths(shape, (axis, t.cross(axis), t))[0], 1))
            return axis, best.cross(axis), best
    axes = _axes(shape)
    sizes = []
    for a in axes:
        ds = [v.Point.dot(a) for v in shape.Vertexes] or [0.0]
        bb = fc_export.to_view(shape, (axes[0], axes[1], axes[2])).BoundBox
        sizes.append(max(max(ds) - min(ds), (bb.XLength, bb.YLength, bb.ZLength)[axes.index(a)]))
    rows = []
    for k, a in enumerate(axes):
        i, j = [x for x in range(3) if x != k]
        holes = sum(1 for st in stacks if abs(V(*st["a"]).dot(a)) > 1 - 1e-6)
        rows.append((sizes[i] * sizes[j], holes, k))
    largest = max(row[0] for row in rows)
    score = [(row[0] / largest + 0.5 * (row[1] / len(stacks) if stacks else 0), row[2]) for row in rows]
    k = max(score, key=lambda x: (round(x[0], 3), x[1]))[1]
    i, j = [x for x in range(3) if x != k]
    if sizes[j] > sizes[i] * 1.001:
        i, j = j, i
    best = None
    for t in (axes[k], -axes[k]):
        r = axes[i]
        if t.cross(r).dot(axes[j]) < 0 and i > j:
            r = -r
        frame = (r, t.cross(r), t)
        seen, hidden = _lengths(shape, frame)
        if best is None or hidden < best[0] - 0.01 * (seen + hidden):
            best = (hidden, frame)
    return best[1]


def signature(shape):
    faces, points = shape.Faces, [v.Point for v in shape.Vertexes]
    plain = [f for f in faces if isinstance(f.Surface, coils.PLAIN)]
    if len(plain) == len(faces):
        c = shape.CenterOfGravity if shape.Solids else V()
        sizes = shape.Volume, shape.Area, c.x, c.y, c.z
    else:
        sizes = *(sum(getattr(p, k) ** 2 for p in points) for k in "xyz"), sum(f.Area for f in plain), len(plain)
    return [len(faces), len(shape.Edges), len(points)] + [round(x, 4) for x in (
        *sizes, sum(p.x for p in points), sum(p.y for p in points), sum(p.z for p in points))]


def same_model(a, b):
    return a[:3] == b[:3] and all(abs(x - y) <= 1e-3 + 1e-6 * abs(x) for x, y in zip(a[3:], b[3:]))


def settings(card, options, mass):
    cfg = {"tr": [x for x in card.get("tr") or [] if x.strip()], "technology": card.get("technology") or None,
           "formats": [f for f in options.get("formats") or FORMATS]}
    if options.get("iso") is not None:
        cfg["iso"] = bool(options["iso"])
    if mass is not None:
        cfg["mass_kg"] = mass
    if card.get("ra"):
        cfg["ra"] = card["ra"]
    if options.get("scale"):
        a, b = options["scale"]
        cfg["min_scale"] = cfg["max_scale"] = a / b
    return cfg


def read(source, options=None, general=None, first=None):
    from hybriddesign.drawdocs.eskd import fc_export
    options, solid = options or {}, source["shape"]
    source = _uncoiled(source)

    def begun(own):
        try:
            first({"label": source["label"], "volume": solid.Volume, "frame": own["frame"], "milled": own, "model": signature(solid)})
        except Exception:
            _log("the first look at %s" % source["label"])
    record, why = (None, general) if general else _planned(source, options, begun if first and len(solid.Faces) > DRAFT else None)
    if record is None:
        frame = main_frame(source["shape"], options.get("side") or "auto", options.get("turn") or 0)
        record = fc_export.part_record(source, frame)
        record["frame"] = [[v.x, v.y, v.z] for v in frame]
        record["general"] = why
    record.update(model=signature(solid), volume=solid.Volume, told=source["told"])
    own, names = planned(record), source.get("origins") or ()
    if own and source["shape"] is solid and len(own["faces"]) == len(names):
        for f, came in zip(own["faces"], names):
            f["from"] = came
    return record


def _uncoiled(source):
    shape, found = coils.smooth(source["shape"])
    holes, studs, turns = [dict(o) for o in source["holes"]], [], []
    told = [(True, "резьба отверстия «%s» из истории модели не прочитана: напишите её сами" % label) for label in source.get("unread") or ()]
    for th in found:
        named, a, c = threads.of_coils(th, th["starts"]), V(*th["a"]), V(*th["c"])

        th["turns"] = next((t for t in turns if t[1] == th["starts"] and abs(t[0] - th["pitch"]) < 0.01 * th["pitch"]), None)
        if th["turns"] is None:
            th["turns"] = [round(th["pitch"], 4), th["starts"]]
            turns.append(th["turns"])
        start, length = c.dot(a) + th["span"][0], th["span"][1] - th["span"][0]
        own = [o for o in holes if o["threaded"] and th["inner"] and abs(o["d"] / 2 - th["crest"]) < 0.5 * th["pitch"] and any(
            abs(V(*ax).dot(a)) > 1 - 1e-6 and (V(*p) - c).cross(a).Length < 0.01 for ax, p, _t in o["axes"])]
        for o in own:
            o.update(d=2 * th["crest"], turns=th["turns"])
        if not th["sure"]:
            told.append((True, "шаг резьбы %s по виткам модели не определён надёжно: проверьте обозначение" % named["size"].replace(".", ",")))
        words = named["size"].replace(".", ",") + ("×%s" % ("%g" % named["pitch"]).replace(".", ",") if named["fine"] else "")
        if not named["name"]:
            told.append((True, "резьба %s с шагом %s не стандартная: покажите её профиль и размеры сами" % (words, ("%.4g" % th["pitch"]).replace(".", ","))))
        elif not own:
            told.append((False, "Резьба %s узнана по виткам модели, поле допуска взято обычное: проверьте обозначение." % words))
        if own:
            continue
        row = {"named": {k: named[k] for k in ("size", "pitch", "fine", "cls")}, "nominal": named["nominal"], "turns": th["turns"]}
        if th["inner"]:
            holes.append(dict(row, name="", label="", d=2 * th["crest"], axes=[[list(a), list(c), start]], threaded=True, type="", tapered=False, left=th["left"],
                              size=named["size"], depth=length, thread_depth_type="Dimension", depth_type="", cosmetic=False, model_thread=True, drill_point="",
                              drill_angle=None))
            holes[-1]["class"] = named["cls"]
        else:
            studs.append(dict(row["named"], nominal=named["nominal"], inferred=False, turns=th["turns"], a=list(a), c=list(c), r=th["crest"], root=th["root"],
                              span=th["span"]))
    odd = {o["class"]: o["size"].partition("x")[0] for o in source["holes"] if o["threaded"] and re.match(r"^M\d", o["size"])
           and o["class"] not in (None, "", "None", *threads.CLASSES)}
    told += [(None, "Поле допуска резьбы %s в модели %s: FreeCAD ставит его сам, в ГОСТ 16093 такого нет. На листе %s." % (
        size, cls, threads.class_of(size, cls))) for cls, size in odd.items()]
    return dict(source, shape=shape, holes=holes, studs=studs, told=told)


def _planned(source, options, begun=None):
    from hybriddesign.drawdocs.auto import milled, turned
    from hybriddesign.drawdocs.eskd import fc_export
    shape, side, turn = source["shape"], options.get("side") or "auto", options.get("turn") or 0
    if len(shape.Solids) != 1:
        return None, "тел в детали: %d" % len(shape.Solids)
    stacks = fc_export.hole_stacks(shape)
    fc_export.add_threads(stacks, source["holes"])
    if isinstance(side, str) and side != "auto":
        side = SIDES[side]
    ask = {"turned": lambda whole: turned.read(shape, stacks, side, turn, whole, source.get("studs", ())),
           "milled": lambda whole: milled.read(shape, stacks, main_frame(shape, side, turn, stacks), whole, source.get("studs", ()), begun)}
    kinds = ["milled"] if turned.axis_line(shape) is None else ["turned", "milled"]
    rows, why = [], ""
    for whole in (False, True):
        for kind in kinds if not whole else [kind for _n, kind in sorted(rows, key=lambda row: row[0])]:
            try:
                found = ask[kind](whole)
            except Exception as e:
                _log("reading %s as a %s part" % (source["label"], kind))
                why = "разбор детали прервался: %s" % type(e).__name__
                continue
            if "views" in found:
                found["strange"] = _faces(shape, found["rest"])
                return {"label": source["label"], "volume": shape.Volume, "area": shape.Area, "frame": found["frame"], kind: found}, None
            rows.append((len(found["rest"]), kind))
    return None, why


SURFACES = {"Plane": "плоскость", "Cylinder": "цилиндр", "Cone": "конус", "Toroid": "тор", "Sphere": "сфера", "BSplineSurface": "сплайн",
            "BezierSurface": "сплайн", "SurfaceOfRevolution": "вращения", "SurfaceOfExtrusion": "выдавливания"}


def _faces(shape, numbers):
    faces = shape.Faces
    kind = lambda n: SURFACES.get(type(faces[n].Surface).__name__, "другая")
    words = ", ".join("Face%d (%s)" % (n + 1, kind(n)) for n in numbers[:4])
    return words + (" и ещё %d" % (len(numbers) - 4) if len(numbers) > 4 else "")


def _log(what):
    App.Console.PrintLog("DrawDocs, %s: %s\n" % (what, traceback.format_exc()))


def _plain(text):
    for hint in (r"\s*\([^()]*cfg\[[^()]*\)",
                 r"\s*[—;,]\s*(?:либо\s|задайте\s|нужен\s)?[^—;,(]*cfg\[[^\]]*\][^—;,(]*?(?=\s*(?:[—;,(]|$))",
                 r":?\s*cfg\[[^\]]*\](?:\s*=\s*\[.*?\](?=\s*(?:\(|$))|\s*=\s*\S+)?"):
        text = re.sub(hint, "", text)
    return text


def planned(record):
    return record and (record.get("turned") or record.get("milled"))


def compose(record, card, options=None, look=None, layout=None, edits=None, was=None):
    options = options or {}
    with standards.active(options.get("standard")) as standard, progress.search(SEARCH_S):
        return _compose(record, card, options, standard, look, layout, edits, was)


def _compose(record, card, options, standard, look, layout, edits, was):
    from hybriddesign.drawdocs.eskd import part_sheet
    start = time.time()
    mass = record["volume"] * card["density"] / 1e6 if card.get("density") else None
    own = planned(record)
    title = {k: card.get(k) or "" for k in ("designation", "name", "material", "date", "lit", "org", "ver", "tolerances")}
    title["material"] = title["material"].replace(" / ", "\n")
    title["signs"] = card.get("signs") or {}
    author = title["signs"].get("Разраб.", "")

    def answer(report, doc, edits=None):
        keep = ("format", "formats", "scale", "pages", "release_ok", "errors", "warnings", "notes", "tt", "completeness", "inner", "anew")
        said = dict({k: report.get(k) for k in keep}, print=list(report.get("print", doc.warnings)), checked=report["oracle"]["checked"],
                    iso=bool(report.get("iso")))
        for k in ("errors", "warnings", "notes"):
            said[k] = [standard.finding(_plain(t)) for t in said[k] or []]
        for words, printed in standard.false(doc.said):
            said["errors"].append("надпись «%s» напечатана как «%s»: числа или знаки не те" % (words, printed))
            said["release_ok"] = False
        said["warnings"] += ["по-русски осталось: «%s»" % t for t in standard.left(doc.sheets)]
        for wrong, words in record.get("told", ()):
            said["errors" if wrong else "notes" if wrong is None else "warnings"].insert(0, standard.finding(words))
            said["release_ok"] = said["release_ok"] and not wrong
        if record.get("general"):
            said["notes"].append("Начерчено общим планировщиком, размеры в таблицах. Причина: %s." % record["general"])
        by = "general" if not own else "planner" if report.get("layout") else "draft"
        return {"pages": doc.sheets, "report": said, "by": by, "layout": report.get("layout"),
                "frame": record["frame"], "model": record["model"], "mass": mass, "edits": edits, "seconds": round(time.time() - start, 2)}
    if not own:
        return answer(*part_sheet.draw(record, lambda: settings(card, options, mass), title, author))
    from hybriddesign.drawdocs.auto import sheet
    made = lambda how, edits: sheet.again(own, settings(card, options, mass), title, author, how, edits)
    if layout is not None:
        if edits and was is not None:
            from hybriddesign.drawdocs.auto import edit
            edits = edit.fitting(layout, edits, own, was)[0]
        drawn = made(layout, edits)
        return drawn and answer(*drawn, edits)
    draft = lambda: sheet.draft(own, settings(card, options, mass), title, author)
    if options.get("draft"):
        report, doc = draft()
        return answer(dict(report, errors=[options["draft"]] + report["errors"]), doc)
    show = (lambda: look(answer(*draft()))) if look else lambda: None
    if len(own["faces"]) > DRAFT:
        show()
        show = lambda: None
    with progress.meanwhile(show):
        report, doc = sheet.draw(own, settings(card, options, mass), title, author, edits, was)
    if edits:
        from hybriddesign.drawdocs.auto import edit
        try:
            edits, told = edit.fitting(report["layout"], edits, own, was)
            report, doc = made(report["layout"], edits)
            report["warnings"] = told + report["warnings"]
        except Exception as e:
            App.Console.PrintLog("[HD] drawing: the changes by hand did not go on the new sheet: %s\n" % traceback.format_exc())
            report["warnings"].insert(0, "правки вручную на новый лист не перенесены: %s" % e)
    return answer(report, doc, edits)


def draw(source, card, options=None):
    start = time.time()
    answer = compose(read(source, options), card, options)
    answer["seconds"] = round(time.time() - start, 2)
    return answer


def request(source, options, card, edits=None, was=None):
    shapes = {"part": source["shape"]}
    blends = []
    for n, blend in enumerate(source["blends"]):
        name = "blend%d" % n
        if blend["faces"].Faces:
            shapes[name] = blend["faces"]
            blends.append(dict({k: v for k, v in blend.items() if k != "faces"}, faces=name))
    return shapes, {"label": source["label"], "holes": source["holes"], "blends": blends, "origins": source.get("origins"),
                    "unread": source.get("unread"), "options": options, "card": card, "edits": edits, "was": was}


def job(shapes, request, tell=None):
    with progress.heard(tell):
        return _job(shapes, request)


def _job(shapes, request):
    record, options, card, by_hand = request.get("record"), request["options"], request["card"], {k: request.get(k) for k in ("edits", "was")}
    if record is not None:
        return dict(compose(record, card, options, **by_hand), record=record)
    source = {"label": request["label"], "shape": shapes["part"], "holes": request["holes"], "origins": request.get("origins"), "unread": request.get("unread"),
              "blends": [dict(b, faces=shapes[b["faces"]]) for b in request["blends"]]}
    progress.tell("Reading the part: %d faces..." % len(source["shape"].Faces))
    look = (lambda answer: progress.tell("Placing the sizes...", answer)) if progress.waited() else None
    record = read(source, options, first=look and (lambda begun: progress.tell("Drawing the views of the part...", compose(
        begun, card, dict(options, draft="деталь ещё читается: на листе только главный вид", iso=False)))))
    try:
        return dict(compose(record, card, options, look, **by_hand), record=record)
    except Exception as e:
        if "general" in record:
            raise
        _log("drawing %s by the planner of its kind" % source["label"])
        why = "расстановка размеров прервалась: %s" % type(e).__name__
        if len(source["shape"].Faces) > GENERAL:
            return dict(compose(record, card, dict(options, draft=why)), record=record)
        record = read(source, options, general=why)
        return dict(compose(record, card, options), record=record)
