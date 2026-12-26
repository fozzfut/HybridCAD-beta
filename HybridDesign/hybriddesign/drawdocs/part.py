# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The drawing of one part, as work without a window and without a document."""
import math
import re
import time
import traceback

import FreeCAD as App
import Part

from . import progress, standards

V = App.Vector

SIDES = {"front": ((1, 0, 0), (0, 0, 1), (0, -1, 0)), "back": ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
         "right": ((0, 1, 0), (0, 0, 1), (1, 0, 0)), "left": ((0, -1, 0), (0, 0, 1), (-1, 0, 0)),
         "top": ((1, 0, 0), (0, 1, 0), (0, 0, 1)), "bottom": ((1, 0, 0), (0, -1, 0), (0, 0, -1))}
FORMATS = ("A4", "A3", "A2", "A1")
SEARCH_S = 30
DRAFT = 40
GENERAL = 150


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
    c = shape.CenterOfGravity if shape.Solids else V()
    points = [v.Point for v in shape.Vertexes]
    return [len(shape.Faces), len(shape.Edges), len(points)] + [round(x, 4) for x in (
        shape.Volume, shape.Area, c.x, c.y, c.z, sum(p.x for p in points), sum(p.y for p in points), sum(p.z for p in points))]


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


def read(source, options=None, general=None):
    from hybriddesign.drawdocs.eskd import fc_export
    options = options or {}
    record, why = (None, general) if general else _planned(source, options)
    if record is None:
        frame = main_frame(source["shape"], options.get("side") or "auto", options.get("turn") or 0)
        record = fc_export.part_record(source, frame)
        record["frame"] = [[v.x, v.y, v.z] for v in frame]
        record["general"] = why
    record["model"] = signature(source["shape"])
    return record


def _planned(source, options):
    from hybriddesign.drawdocs.auto import milled, turned
    from hybriddesign.drawdocs.eskd import fc_export
    shape, side, turn = source["shape"], options.get("side") or "auto", options.get("turn") or 0
    if len(shape.Solids) != 1:
        return None, "тел в детали: %d" % len(shape.Solids)
    stacks = fc_export.hole_stacks(shape)
    fc_export.add_threads(stacks, source["holes"])
    if isinstance(side, str) and side != "auto":
        side = SIDES[side]
    ask = {"turned": lambda whole: turned.read(shape, stacks, side, turn, whole),
           "milled": lambda whole: milled.read(shape, stacks, main_frame(shape, side, turn, stacks), whole)}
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


def compose(record, card, options=None, look=None):
    options = options or {}
    with standards.active(options.get("standard")) as standard, progress.search(SEARCH_S):
        return _compose(record, card, options, standard, look)


def _compose(record, card, options, standard, look):
    from hybriddesign.drawdocs.eskd import part_sheet
    start = time.time()
    mass = record["volume"] * card["density"] / 1e6 if card.get("density") else None
    title = {k: card.get(k) or "" for k in ("designation", "name", "material", "date", "lit", "org", "ver", "tolerances")}
    title["material"] = title["material"].replace(" / ", "\n")
    title["signs"] = card.get("signs") or {}
    author = title["signs"].get("Разраб.", "")

    def answer(report, doc):
        keep = ("format", "formats", "scale", "pages", "release_ok", "errors", "warnings", "notes", "tt", "completeness")
        said = dict({k: report.get(k) for k in keep}, print=list(doc.warnings), checked=report["oracle"]["checked"], iso=bool(report.get("iso")))
        for k in ("errors", "warnings", "notes"):
            said[k] = [standard.finding(_plain(t)) for t in said[k] or []]
        for words, printed in standard.false(doc.said):
            said["errors"].append("надпись «%s» напечатана как «%s»: числа или знаки не те" % (words, printed))
            said["release_ok"] = False
        said["warnings"] += ["по-русски осталось: «%s»" % t for t in standard.left(doc.sheets)]
        if record.get("general"):
            said["notes"].append("Начерчено общим планировщиком, размеры в таблицах. Причина: %s." % record["general"])
        return {"pages": doc.sheets, "report": said,
                "frame": record["frame"], "model": record["model"], "mass": mass, "seconds": round(time.time() - start, 2)}
    own = record.get("turned") or record.get("milled")
    if not own:
        return answer(*part_sheet.draw(record, lambda: settings(card, options, mass), title, author))
    from hybriddesign.drawdocs.auto import sheet
    if options.get("draft"):
        report, doc = sheet.draft(own, settings(card, options, mass), title, author)
        return answer(dict(report, errors=[options["draft"]] + report["errors"]), doc)
    if look and len(own["faces"]) > DRAFT:
        look(answer(*sheet.draft(own, settings(card, options, mass), title, author)))
    return answer(*sheet.draw(own, settings(card, options, mass), title, author))


def draw(source, card, options=None):
    start = time.time()
    answer = compose(read(source, options), card, options)
    answer["seconds"] = round(time.time() - start, 2)
    return answer


def request(source, options, card):
    shapes = {"part": source["shape"]}
    blends = []
    for n, blend in enumerate(source["blends"]):
        name = "blend%d" % n
        if blend["faces"].Faces:
            shapes[name] = blend["faces"]
            blends.append(dict({k: v for k, v in blend.items() if k != "faces"}, faces=name))
    return shapes, {"label": source["label"], "holes": source["holes"], "blends": blends, "options": options, "card": card}


def job(shapes, request, tell=None):
    with progress.heard(tell):
        return _job(shapes, request)


def _job(shapes, request):
    record, options, card = request.get("record"), request["options"], request["card"]
    if record is not None:
        return dict(compose(record, card, options), record=record)
    source = {"label": request["label"], "shape": shapes["part"], "holes": request["holes"],
              "blends": [dict(b, faces=shapes[b["faces"]]) for b in request["blends"]]}
    progress.tell("Reading the part: %d faces..." % len(source["shape"].Faces))
    record = read(source, options)
    look = (lambda answer: progress.tell("Placing the sizes...", answer)) if progress.waited() else None
    try:
        return dict(compose(record, card, options, look), record=record)
    except Exception as e:
        if "general" in record:
            raise
        _log("drawing %s by the planner of its kind" % source["label"])
        why = "расстановка размеров прервалась: %s" % type(e).__name__
        if len(source["shape"].Faces) > GENERAL:
            return dict(compose(record, card, dict(options, draft=why)), record=record)
        record = read(source, options, general=why)
        return dict(compose(record, card, options), record=record)
