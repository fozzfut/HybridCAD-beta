# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Exact repair of a solid whose faces are wider than their surface's period, such as a long thread."""
import math
import re
import time

import FreeCAD as App
import Part

from hybriddesign import HDError, log

SLACK = 2e-9
MAX_OVERSHOOT = 1e-3
ISO = 1e-12
AREA_TOL = 1e-3
VOLUME_TOL = 1e-6
_FLAGS = re.compile(r"^[01]{7}$")
_C2D_FIXED = {1: 4, 2: 7, 3: 8, 4: 7, 5: 8}


class RepairError(HDError):
    pass


def overshoots(face):
    out = []
    try:
        surface = face.Surface
        u0, u1, v0, v1 = face.ParameterRange
    except Exception:
        return out
    for d, lo, hi, periodic, period in ((0, u0, u1, "isUPeriodic", "UPeriod"), (1, v0, v1, "isVPeriodic", "VPeriod")):
        try:
            if getattr(surface, periodic)():
                over = (hi - lo) - getattr(surface, period)()
                if over > SLACK:
                    out.append((d, over))
        except Exception:
            continue
    return out


def wide_faces(shape):
    return [i for i, f in enumerate(getattr(shape, "Faces", [])) if any(o <= MAX_OVERSHOOT for _, o in overshoots(f))]


def _c2d_end(tokens, i):
    kind = int(tokens[i])
    if kind in _C2D_FIXED:
        return i + 1 + _C2D_FIXED[kind]
    if kind == 6:
        rational, degree = int(tokens[i + 1]), int(tokens[i + 2])
        return i + 3 + (degree + 1) * (2 + rational)
    if kind == 7:
        rational, nbpoles, nbknots = int(tokens[i + 1]), int(tokens[i + 4]), int(tokens[i + 5])
        return i + 6 + nbpoles * (2 + rational) + 2 * nbknots
    if kind == 8:
        return _c2d_end(tokens, i + 3)
    if kind == 9:
        return _c2d_end(tokens, i + 2)
    raise RepairError("unknown 2D curve type %d in the BREP text" % kind)


class _Curve2d(object):
    def __init__(self, tokens):
        self.tokens = tokens
        self.kind = int(tokens[0])
        self._geom = None

    def spline(self):
        t = self.tokens
        rational, periodic, degree = int(t[1]), int(t[2]), int(t[3])
        nbpoles, nbknots = int(t[4]), int(t[5])
        step = 2 + rational
        raw = [float(x) for x in t[6:6 + nbpoles * step]]
        poles = [(raw[k * step], raw[k * step + 1]) for k in range(nbpoles)]
        weights = [raw[k * step + 2] for k in range(nbpoles)] if rational else None
        tail = t[6 + nbpoles * step:6 + nbpoles * step + 2 * nbknots]
        knots = [float(tail[2 * k]) for k in range(nbknots)]
        mults = [int(tail[2 * k + 1]) for k in range(nbknots)]
        return bool(rational), bool(periodic), degree, poles, weights, knots, mults

    def geometry(self):
        if self._geom is None:
            import FreeCAD as App
            if self.kind == 7:
                rational, periodic, degree, poles, weights, knots, mults = self.spline()
                c = Part.Geom2d.BSplineCurve2d()
                c.buildFromPolesMultsKnots([App.Base.Vector2d(x, y) for x, y in poles], mults, knots, periodic, degree,
                                           weights)
                self._geom = c
            elif self.kind == 1:
                self._geom = tuple(float(x) for x in self.tokens[1:5])
            else:
                raise RepairError("a pcurve of type %d cannot be moved exactly" % self.kind)
        return self._geom

    def value(self, t):
        g = self.geometry()
        if self.kind == 1:
            return g[0] + t * g[2], g[1] + t * g[3]
        p = g.value(t)
        return p.x, p.y

    def extent(self, first, last, d, samples=64):
        values = [self.value(first + (last - first) * k / samples)[d] for k in range(samples + 1)]
        return min(values), max(values)

    def iso(self, first, last, d):
        lo, hi = self.extent(first, last, d, 8)
        return 0.5 * (lo + hi) if hi - lo <= ISO else None


def _spline_tokens(rational, degree, poles, weights, knots, mults):
    out = ["7", "1" if rational else "0", "0", str(degree), str(len(poles)), str(len(knots))]
    for k, (x, y) in enumerate(poles):
        out += [repr(float(x)), repr(float(y))]
        if rational:
            out.append(repr(float(weights[k])))
    for k, m in zip(knots, mults):
        out += [repr(float(k)), str(int(m))]
    return out


def _clamped(curve, first, last, d, lo, hi, limit):
    ca, cb = curve.value(first)[d], curve.value(last)[d]
    da = lo - ca if ca < lo - ISO else (hi - ca if ca > hi + ISO else 0.0)
    db = lo - cb if cb < lo - ISO else (hi - cb if cb > hi + ISO else 0.0)
    if da == 0.0 and db == 0.0:
        return None
    if abs(da) > limit or abs(db) > limit:
        raise RepairError("a pcurve ends %.3g past its face's window" % max(abs(da), abs(db)))
    if curve.kind == 1:
        x, y, dx, dy = curve.geometry()
        if abs(ca - cb) <= ISO and abs(da - db) <= ISO:
            moved = [x + da, y] if d == 0 else [x, y + da]
            return ["1", repr(moved[0]), repr(moved[1]), repr(dx), repr(dy)]
        a, b = list(curve.value(first)), list(curve.value(last))
        a[d] += da
        b[d] += db
        return _spline_tokens(False, 1, [a, b], None, [first, last], [2, 2])
    if curve.kind != 7:
        raise RepairError("a pcurve of type %d cannot be moved exactly" % curve.kind)
    rational, periodic, degree, poles, weights, knots, mults = curve.spline()
    clamped_ends = mults[0] == degree + 1 and mults[-1] == degree + 1
    if periodic or not clamped_ends or first > knots[0] + 1e-12 or last < knots[-1] - 1e-12:
        piece = curve.geometry().copy()
        if piece.isPeriodic():
            piece.setNotPeriodic()
        piece.segment(first, last)
        poles = [(p.x, p.y) for p in piece.getPoles()]
        weights = list(piece.getWeights()) if rational else None
        knots, mults, degree = list(piece.getKnots()), list(piece.getMultiplicities()), piece.Degree
        if mults[0] != degree + 1 or mults[-1] != degree + 1:
            raise RepairError("a B-spline pcurve without clamped ends")
    poles = [list(p) for p in poles]
    poles[0][d] += da
    poles[-1][d] += db
    return _spline_tokens(rational, degree, poles, weights, knots, mults)


class _Brep(object):
    def __init__(self, text):
        self.lines = text.split("\n")
        m = re.search(r"CASCADE Topology V(\d+)", text[:400])
        self.version = int(m.group(1)) if m else 1
        head = {}
        for i, line in enumerate(self.lines):
            parts = line.split()
            if len(parts) == 2 and parts[0] in ("Curve2ds", "Curves", "TShapes") and parts[1].isdigit():
                head.setdefault(parts[0], (i, int(parts[1])))
        if any(k not in head for k in ("Curve2ds", "Curves", "TShapes")):
            raise RepairError("the BREP text has no 2D curve or shape table")
        c_line, count = head["Curve2ds"]
        tokens = " ".join(self.lines[c_line + 1:head["Curves"][0]]).split()
        self.c2d_span = (c_line, head["Curves"][0])
        self.curves = []
        i = 0
        while i < len(tokens):
            j = _c2d_end(tokens, i)
            self.curves.append(tokens[i:j])
            i = j
        if len(self.curves) != count:
            raise RepairError("read %d of %d 2D curves" % (len(self.curves), count))
        t_line, self.count = head["TShapes"]
        self.records = []
        i = t_line + 1
        for _ in range(self.count):
            kind = self.lines[i].strip()
            i += 1
            geom = []
            while not _FLAGS.match(self.lines[i].strip()):
                geom.append(i)
                i += 1
            i += 1
            refs = []
            while True:
                parts = self.lines[i].split()
                i += 1
                refs.extend(parts)
                if "*" in parts:
                    break
            refs = refs[:refs.index("*")]
            self.records.append((kind, geom, [(refs[k], int(refs[k + 1])) for k in range(0, len(refs), 2)]))
        while i < len(self.lines) and not self.lines[i].split():
            i += 1
        root = self.lines[i].split()
        self.root = self._position(root[0])

    def _position(self, ref):
        return self.count - int(ref[1:])

    def below(self, pos, kind):
        out, seen = [], set()

        def visit(p):
            k, _geom, refs = self.records[p]
            if k == kind:
                if p not in seen:
                    seen.add(p)
                    out.append(p)
                return
            for ref, _loc in refs:
                visit(self._position(ref))

        visit(pos)
        return out

    def faces(self):
        return self.below(self.root, "Fa")

    def face_surface(self, pos):
        first = self.lines[self.records[pos][1][0]].split()
        return int(first[2]), int(first[3])

    def pcurve_lines(self, edge_pos, surface, location):
        geom = self.records[edge_pos][1]
        found = []
        k = 1
        while k < len(geom):
            parts = self.lines[geom[k]].split()
            if parts == ["0"]:
                break
            if parts and parts[0] in ("2", "3"):
                surf, loc = (int(parts[2]), int(parts[3])) if parts[0] == "2" else (int(parts[3]), int(parts[4]))
                if surf == surface:
                    found.append((geom[k], parts, loc))
                if self.version == 2:
                    k += 1
            k += 1
        exact = [(i, p) for i, p, loc in found if loc == location]
        if len(exact) == 1:
            return exact
        if len(found) == 1:
            return [(found[0][0], found[0][1])]
        raise RepairError("an edge has %d pcurves on one face's surface" % len(found))

    def text(self, edits):
        lines = list(self.lines)
        for index, parts in edits.items():
            lines[index] = " ".join(parts)
        start, stop = self.c2d_span
        table = ["Curve2ds %d" % len(self.curves)] + [" ".join(c) for c in self.curves]
        return "\n".join(lines[:start] + table + lines[stop:])


def repair(shape):
    wide = wide_faces(shape)
    if not wide:
        return None, ""
    fixed, worst = _rewrite(shape, wide)
    _check(shape, fixed, wide)
    what = "%d face%s up to %.2g past %s period" % (len(wide), "" if len(wide) == 1 else "s", worst,
                                                     "its" if len(wide) == 1 else "their")
    log("pcurve repair: %s" % what)
    return fixed, what


def _window(uses, d, lo0, hi0, over, period):
    ends, candidates = [], [lo0 + 0.5 * over]
    for _line, _parts, curves, first, last in uses:
        for _slot, c in curves:
            ends.extend((c.value(first)[d], c.value(last)[d]))
            at = c.iso(first, last, d)
            if at is None:
                continue
            if abs(at - lo0) <= over + ISO:
                candidates.append(at)
            if abs(at - hi0) <= over + ISO:
                candidates.append(at - period)

    def cost(lo):
        hi = lo + period
        moves = [m for m in (max(lo - x, x - hi, 0.0) for x in ends) if m > ISO]
        return len(moves), max(moves) if moves else 0.0

    return min(candidates, key=cost)


def _rewrite(shape, wide):
    faces = shape.Faces
    brep = _Brep(shape.exportBrepToString())
    order = brep.faces()
    if len(order) != len(faces):
        raise RepairError("the BREP text holds %d faces, the shape %d" % (len(order), len(faces)))
    edits = {}
    worst = 0.0
    for index in wide:
        face = faces[index]
        pos = order[index]
        surface, location = brep.face_surface(pos)
        uses = []
        for edge_pos in brep.below(pos, "Ed"):
            for line, parts in brep.pcurve_lines(edge_pos, surface, location):
                if parts[0] == "2":
                    slots = [(1, int(parts[1]))]
                    first, last = float(parts[4]), float(parts[5])
                else:
                    slots = [(1, int(parts[1])), (2, int(parts[2][:-2]))]
                    first, last = float(parts[5]), float(parts[6])
                if line in edits:
                    raise RepairError("an edge bounds two repaired faces on one surface")
                uses.append((line, parts, [(slot, _Curve2d(brep.curves[c - 1])) for slot, c in slots], first, last))
        u0, u1, v0, v1 = face.ParameterRange
        new_parts = {line: list(parts) for line, parts, _c, _f, _l in uses}
        for d, over in overshoots(face):
            if over > MAX_OVERSHOOT:
                continue
            lo0, hi0 = (u0, u1) if d == 0 else (v0, v1)
            period = face.Surface.UPeriod() if d == 0 else face.Surface.VPeriod()

            ext = [c.extent(f, l, d) for _line, _p, curves, f, l in uses for _s, c in curves]
            if abs(min(e[0] for e in ext) - lo0) > 1e-5 or abs(max(e[1] for e in ext) - hi0) > 1e-5:
                raise RepairError("face %d of the BREP text is not face %d of the shape" % (index + 1, index + 1))
            lo = _window(uses, d, lo0, hi0, over, period)
            hi = lo + period
            for line, _p, curves, f, l in uses:
                for slot, c in curves:
                    tokens = _clamped(c, f, l, d, lo, hi, over + ISO)
                    if tokens is None:
                        continue
                    brep.curves.append(tokens)

                    suffix = new_parts[line][slot][-2:] if slot == 2 else ""
                    new_parts[line][slot] = str(len(brep.curves)) + suffix
            worst = max(worst, over)
        for line, parts, _c, _f, _l in uses:
            if new_parts[line] != list(parts):
                edits[line] = new_parts[line]
    if not edits:
        raise RepairError("no pcurve of the wide faces could be moved")
    fixed = Part.Shape()
    fixed.importBrepFromString(brep.text(edits), False)
    return fixed, worst


def _check(before, after, wide):
    if after.isNull() or after.ShapeType != before.ShapeType:
        raise RepairError("the repaired text reads back as %s" % ("nothing" if after.isNull() else after.ShapeType))
    for attr in ("Solids", "Faces", "Edges", "Vertexes"):
        if len(getattr(after, attr)) != len(getattr(before, attr)):
            raise RepairError("the repair changed the number of %s" % attr.lower())
    if not after.isValid():
        raise RepairError("the repaired shape is not valid")
    if before.Solids:
        if abs(after.Volume - before.Volume) > VOLUME_TOL * abs(before.Volume) + 1e-9:
            raise RepairError("the repair changed the volume from %.6f to %.6f mm3" % (before.Volume, after.Volume))
    for index in wide:
        a, b = before.Faces[index], after.Faces[index]
        if any(o <= MAX_OVERSHOOT for _, o in overshoots(b)):
            raise RepairError("face %d is still wider than its period" % (index + 1))
        if abs(b.Area - a.Area) > AREA_TOL * a.Area:
            raise RepairError("face %d changed its area from %.6f to %.6f mm2" % (index + 1, a.Area, b.Area))


PROBE_OVERSHOOT = 3e-5
PROBE_AT = (12.0, 0.0, 5.0)
PROBE_TOLERANCE = 1e-6
_kernel_verdict = None


def half_turned_cylinder(over, r=10.0, h=30.0, tol=1e-3):
    shape = Part.makeCylinder(r, h)
    brep = _Brep(shape.exportBrepToString())
    k = [i for i, f in enumerate(shape.Faces) if isinstance(f.Surface, Part.Cylinder)][0]
    pos = brep.faces()[k]
    surf, loc = brep.face_surface(pos)
    edits = {}
    s_line = [i for i, line in enumerate(brep.lines) if line.startswith("Surfaces ")][0]
    record = brep.lines[s_line + surf].split()
    if record[0] != "2":
        raise RepairError("the cylinder's surface record starts with %r" % record[0])
    for j in range(7, 13):
        record[j] = repr(-float(record[j]))
    edits[s_line + surf] = record
    for e in brep.below(pos, "Ed"):
        seam = False
        for line, parts in brep.pcurve_lines(e, surf, loc):
            parts = list(parts)
            seam = parts[0] == "3"
            for slot in ([1] if parts[0] == "2" else [1, 2]):
                raw, suffix = (parts[slot][:-2], parts[slot][-2:]) if slot == 2 else (parts[slot], "")
                curve = brep.curves[int(raw) - 1]
                if curve[0] != "1":
                    raise RepairError("a pcurve of the cylinder is of type %s, not a line" % curve[0])
                x = float(curve[1]) - math.pi
                if seam and over and abs(x - math.pi) < 1e-9:
                    x += over
                brep.curves.append(["1", repr(x)] + curve[2:])
                parts[slot] = str(len(brep.curves)) + suffix
            edits[line] = parts
        if seam and over:
            geom = brep.records[e][1]
            edits[geom[0]] = [repr(tol)] + brep.lines[geom[0]].split()[1:]
            for v in brep.below(e, "Ve"):
                edits[brep.records[v][1][0]] = [repr(tol)]
    out = Part.Shape()
    out.importBrepFromString(brep.text(edits), False)
    return out


def wide_face_boolean_is_correct(over):
    at = App.Vector(*PROBE_AT)
    clean = Part.makeCylinder(10.0, 30.0, at)
    tool = half_turned_cylinder(over)
    tool.translate(at)
    block = Part.makeBox(40.0, 40.0, 20.0, App.Vector(-20.0, -20.0, 0.0))
    want_cut, want_common = block.cut(clean), block.common(clean)
    cut, common = block.cut(tool), block.common(tool)
    correct = (len(cut.Solids) == len(want_cut.Solids) and len(common.Solids) == len(want_common.Solids)
               and abs(cut.Volume - want_cut.Volume) <= PROBE_TOLERANCE * want_cut.Volume
               and abs(common.Volume - want_common.Volume) <= PROBE_TOLERANCE * want_common.Volume)
    return correct, "cut %.6f (clean %.6f), common %.6f (clean %.6f)" % (
        cut.Volume, want_cut.Volume, common.Volume, want_common.Volume)


def kernel_mishandles_wide_periodic_faces(refresh=False):
    global _kernel_verdict
    if _kernel_verdict is not None and not refresh:
        return _kernel_verdict
    started = time.perf_counter()
    try:
        control, control_detail = wide_face_boolean_is_correct(0.0)
        if not control:
            log("kernel probe: the one-period control is cut wrong (%s), so faces wider than their period stay suspect"
                % control_detail)
            _kernel_verdict = True
            return True
        correct, detail = wide_face_boolean_is_correct(PROBE_OVERSHOOT)
    except Exception as exc:
        log("kernel probe failed (%s); faces wider than their period stay suspect" % exc)
        _kernel_verdict = True
        return True
    _kernel_verdict = not correct
    log("kernel probe: a Boolean on a face %.0e rad wider than its period comes out %s (%s; %.3f s)"
        % (PROBE_OVERSHOOT, "correct" if correct else "WRONG", detail, time.perf_counter() - started))
    return _kernel_verdict
