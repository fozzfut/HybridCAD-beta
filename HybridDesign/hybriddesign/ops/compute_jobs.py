# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Geometry jobs for the compute pool's worker processes (gui/compute_pool.py)."""
import itertools
import time

VOLUME_TOL = 1e-6


TOUCH_TOL = 1e-4


def _pairs(names, request):
    pairs = request.get("pairs")
    if pairs is not None:
        return [(names[i], names[j]) for i, j in pairs]
    return list(itertools.combinations(names, 2))


def _vec(v):
    return [round(float(v.x), 9), round(float(v.y), 9), round(float(v.z), 9)]


class _Places(dict):
    def __init__(self, shapes, places):
        super().__init__()
        self.shapes, self.places = shapes, places

    def __missing__(self, number):
        import FreeCAD as App
        import Part
        name, matrix = self.places[number]
        self[number] = shape = Part.Shape(self.shapes[name])
        shape.Placement = App.Placement(App.Matrix(*matrix))
        return shape


def interference(shapes, names, request):
    out, distances, places = [], request.get("distances", True), request.get("places")
    if places:
        shapes, names = _Places(shapes, places), range(len(places))
    for a, b in _pairs(names, request):
        sa, sb = shapes[a], shapes[b]
        row = {"a": a, "b": b}
        try:
            if not sa.BoundBox.intersect(sb.BoundBox):
                row.update(clash=False, volume=0.0, distance=float(sa.distToShape(sb)[0]) if distances else None)
                out.append(row)
                continue
        except Exception:
            pass
        try:
            common = sa.common(sb)
            volume = float(common.Volume) if not common.isNull() else 0.0
            if volume > VOLUME_TOL and 2.0 * volume / common.Area <= TOUCH_TOL:
                volume = 0.0
        except Exception as exc:
            row.update(error="the common could not be computed: %s" % exc)
            out.append(row)
            continue
        row.update(clash=volume > VOLUME_TOL, volume=volume)
        if volume <= VOLUME_TOL:
            try:
                row["distance"] = float(sa.distToShape(sb)[0]) if distances else None
            except Exception:
                row["distance"] = None
        else:
            row["distance"] = 0.0
            try:
                row["where"] = _vec(common.BoundBox.Center)
            except Exception:
                pass
        out.append(row)
    return {"pairs": out, "clashes": sum(1 for r in out if r.get("clash"))}


def distance(shapes, names, request):
    out = []
    for a, b in _pairs(names, request):
        try:
            d, points, _info = shapes[a].distToShape(shapes[b])
            out.append({"a": a, "b": b, "distance": float(d),
                        "points": [[_vec(p), _vec(q)] for p, q in points[:4]]})
        except Exception as exc:
            out.append({"a": a, "b": b, "error": str(exc)})
    return {"pairs": out}


def mass(shapes, names, request):
    from hybriddesign.ops import geometry
    out = {}
    for name in names:
        s = shapes[name]
        row = {}
        try:
            row["volume"] = float(s.Volume)
            row["area"] = float(s.Area)
            bb = s.BoundBox
            row["box"] = [_vec(bb.getPoint(0)), [bb.XMax, bb.YMax, bb.ZMax]]
            if s.Solids:
                row["centre_of_mass"] = _vec(geometry.centre_of_mass(s))
        except Exception as exc:
            row["error"] = str(exc)
        out[name] = row
    return {"shapes": out}


def check(shapes, names, request):
    out = {}
    for name in names:
        s = shapes[name]
        row = {"valid": bool(s.isValid())}
        if not row["valid"]:
            try:
                s.check(True)
            except Exception as exc:
                row["why"] = str(exc)[:2000]
        out[name] = row
    return {"shapes": out}


def shell_walls(shapes, names, request):
    from hybriddesign.ops import shell
    return shell.advise(shapes[names[0]], request["faces"], request["side"], request["value"], request["corners"])


def shell_way(shapes, names, request):
    from hybriddesign.ops import shell
    return {"why": shell.why_not(shapes[names[0]], request["faces"], request["value"], request["join"], request["way"])}


def shell_faces(shapes, names, request):
    import Part
    from hybriddesign.ops import shell
    base = shapes[names[0]]
    try:
        made = shell.build(base, request["faces"], request["inside"], request["outside"], request["corners"], request["label"])
    except shell.ShellRefused as exc:
        return {"refused": str(exc)}

    there = [(face.Area, face.CenterOfMass) for face in base.Faces]
    new = [f for f in made.Faces if not any(abs(f.Area - area) < 1e-6 * max(area, 1.0) and (f.CenterOfMass - middle).Length < 1e-6
                                            for area, middle in there)]
    return {"brep": Part.makeCompound(new or made.Faces).exportBrepToString()}


def column(shapes, names, request):
    import FreeCAD as App
    from hybriddesign.ops import extrude
    point, normal = App.Vector(*request["point"]), App.Vector(*request["normal"])
    out = []
    for name, matrix, lo, hi in request["bodies"]:
        try:
            body = shapes[name].transformed(App.Matrix(*matrix), False)
            rows = extrude.column_rows(shapes["profile"], point, normal, body, lo, hi) if hi - lo > 0.0 else []
            out.append([[near, far, volume] for _solid, near, far, volume in rows])
        except Exception as exc:
            out.append({"error": str(exc)})
    return {"rows": out}


def drawing(shapes, names, request, tell):
    from hybriddesign.drawdocs import part
    return part.job(shapes, request, tell)


drawing.tells = True


JOBS = {"interference": interference, "distance": distance, "mass": mass, "check": check, "shell_walls": shell_walls,
        "shell_way": shell_way, "shell": shell_faces, "column": column, "drawing": drawing}


def run(folder, request):
    import Part
    names = list(request.get("names") or [])
    shapes = {}
    for name in names:
        s = Part.Shape()
        s.read(str(folder / (name + ".brep")))
        shapes[name] = s
    kind = request.get("kind")
    if kind not in JOBS:
        raise ValueError("no job %r" % kind)
    start = time.perf_counter()
    if getattr(JOBS[kind], "tells", False):
        from hybriddesign import exchange
        count = itertools.count()
        result = JOBS[kind](shapes, names, request, lambda value: exchange.write_json(folder / ("said-%06d.json" % next(count)), value))
    else:
        result = JOBS[kind](shapes, names, request)
    result["seconds"] = round(time.perf_counter() - start, 3)
    result["ok"] = True
    return result
