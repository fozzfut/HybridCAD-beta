# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Certified check of edge tolerances: does the tolerance stored in an edge match the edge."""
import ctypes
import math
import os
import sys
import time

ABI_VERSION = 2
DLL_NAME = "GeomCertBRepC.dll"
DLL_ENV = "HD_EDGECERT_DLL"


VERDICTS = ("exceeds", "uncertain", "no_pcurve", "not_same_parameter", "coarse", "loose", "ok", "no_face")
_SEVERITY = {v: i for i, v in enumerate(VERDICTS)}

STATUS_NAMES = {
    0: "Done", 1: "BudgetExhausted", 2: "MinWidthReached", 3: "Unsupported", 4: "MissingGeometry",
    5: "InvalidRange", 6: "DegenerateEdge", 7: "Unresolved", 100: "Exception", 101: "BadArgument",
}
STATUS_DONE = 0
STATUS_MISSING = 4


LOOSE_FACTOR = 10.0
LOOSE_FLOOR = 1e-6


COARSE_REL = 2e-5
COARSE_FLOOR = 1e-4
PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign/EdgeTolerance"


def policy():
    out = {"loose_factor": LOOSE_FACTOR, "loose_floor": LOOSE_FLOOR, "coarse_rel": COARSE_REL,
           "coarse_floor": COARSE_FLOOR}
    try:
        import FreeCAD as App
        grp = App.ParamGet(PREF_GROUP)
        for key, name in (("loose_factor", "LooseFactor"), ("loose_floor", "LooseFloor"),
                          ("coarse_rel", "CoarseRel"), ("coarse_floor", "CoarseFloor")):
            v = grp.GetFloat(name, 0.0)
            if v > 0.0:
                out[key] = v
    except Exception:
        pass
    return out


DEFAULT_LADDER = ((None, 4096), (None, 65536), (1e-5, 65536), (1e-5, 1048576))

ESCALATE_MAX_MS = 2000.0
STATUS_BUDGET = 1


EST_MS_PER_USE = 5.0


WARN_SECONDS = 10.0
MIN_DIALOG_MS = 300
WARN_USES = int(WARN_SECONDS * 1000.0 / EST_MS_PER_USE)
DIALOG_MIN_USES = int(MIN_DIALOG_MS / EST_MS_PER_USE)


class EdgeToleranceError(Exception):
    pass


class _Use(ctypes.Structure):
    _fields_ = [("edge", ctypes.c_int), ("face", ctypes.c_int), ("isDegenerate", ctypes.c_int),
                ("hasCurve3d", ctypes.c_int), ("sameParameter", ctypes.c_int), ("sameRange", ctypes.c_int),
                ("tolerance", ctypes.c_double), ("first", ctypes.c_double), ("last", ctypes.c_double),
                ("mid", ctypes.c_double * 3)]


class _Result(ctypes.Structure):
    _fields_ = [("lower", ctypes.c_double), ("upper", ctypes.c_double), ("param", ctypes.c_double),
                ("status", ctypes.c_int), ("nbBounds", ctypes.c_int), ("nbValues", ctypes.c_int),
                ("nbPCurves", ctypes.c_int), ("worstPCurve", ctypes.c_int), ("isDegenerate", ctypes.c_int),
                ("ms", ctypes.c_double)]


_lib = None
_lib_error = None


def library_path():
    explicit = os.environ.get(DLL_ENV)
    if explicit:
        return explicit
    try:
        import FreeCAD
        return os.path.join(FreeCAD.getHomePath(), "bin", DLL_NAME)
    except Exception:
        return os.path.join(os.path.dirname(sys.executable), DLL_NAME)


def _load():
    global _lib, _lib_error
    if _lib is not None:
        return _lib
    if _lib_error is not None:
        raise EdgeToleranceError(_lib_error)
    path = library_path()
    if not os.path.isfile(path):
        _lib_error = "%s not found (%s): this FreeCAD build does not ship the certified edge check" % (DLL_NAME, path)
        raise EdgeToleranceError(_lib_error)
    try:
        lib = ctypes.WinDLL(path) if os.name == "nt" else ctypes.CDLL(path)
    except OSError as exc:
        _lib_error = "cannot load %s: %s" % (path, exc)
        raise EdgeToleranceError(_lib_error)
    lib.gcbw_abi.restype = ctypes.c_int
    if lib.gcbw_abi() != ABI_VERSION:
        _lib_error = "%s has ABI %d, this module needs %d" % (path, lib.gcbw_abi(), ABI_VERSION)
        raise EdgeToleranceError(_lib_error)
    lib.gcbw_open.restype = ctypes.c_void_p
    lib.gcbw_open.argtypes = [ctypes.c_char_p, ctypes.c_longlong, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    lib.gcbw_close.argtypes = [ctypes.c_void_p]
    for name in ("gcbw_nedges", "gcbw_nfaces", "gcbw_nuses"):
        getattr(lib, name).restype = ctypes.c_int
        getattr(lib, name).argtypes = [ctypes.c_void_p]
    lib.gcbw_edge_uses.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    lib.gcbw_edge_uses.restype = ctypes.c_int
    lib.gcbw_use_info.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(_Use)]
    lib.gcbw_use_info.restype = ctypes.c_int
    lib.gcbw_measure.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_double, ctypes.c_int, ctypes.POINTER(_Result)]
    lib.gcbw_measure.restype = ctypes.c_int
    _lib = lib
    return lib


def available():
    try:
        _load()
        return True, library_path()
    except EdgeToleranceError as exc:
        return False, str(exc)


def classify(tolerance, lower, upper, status, same_parameter=True):
    if status == STATUS_MISSING:
        return "no_pcurve"
    if not same_parameter:
        return "not_same_parameter"
    if lower > tolerance:
        return "exceeds"
    if status == STATUS_DONE and upper <= tolerance:
        return "ok"
    return "uncertain"


def classify_edge(tolerance, uses, loose_factor=LOOSE_FACTOR, loose_floor=LOOSE_FLOOR, coarse_min=COARSE_FLOOR):
    if not uses:
        return "no_face"
    worst = min((v for v, _lo, _up in uses), key=lambda v: _SEVERITY[v])
    if worst != "ok":
        return worst
    lower = max(lo for _v, lo, _up in uses)
    upper = max(up for _v, _lo, up in uses)
    if lower >= coarse_min:
        return "coarse"
    if tolerance > loose_floor and tolerance > loose_factor * upper:
        return "loose"
    return "ok"


class Row:
    __slots__ = ("edge", "face", "tolerance", "lower", "upper", "param", "status", "status_name", "verdict",
                 "nb_bounds", "nb_pcurves", "worst_pcurve", "degenerate", "same_parameter", "ms", "first", "last",
                 "rungs", "max_bounds", "abs_tol", "capped")

    def as_dict(self):
        return {name: getattr(self, name) for name in self.__slots__}

    def __repr__(self):
        return "Row(Edge%d/Face%d tol=%.3g [%.3g, %.3g] %s)" % (self.edge, self.face, self.tolerance, self.lower,
                                                                 self.upper, self.verdict)


class Report:
    def __init__(self, rows, edges_requested, cancelled=False, seconds=0.0, params=None, expected_uses=None):
        self.rows = rows

        self.expected_uses = dict(expected_uses or {})
        self.edges_requested = list(edges_requested)
        self.cancelled = cancelled
        self.seconds = seconds
        self.params = params or {}
        self._edge_rows = None

    def edge_rows(self):
        if self._edge_rows is not None:
            return self._edge_rows
        by_edge = {}
        for r in self.rows:
            by_edge.setdefault(r.edge, []).append(r)
        out = {}
        reached = set(by_edge)
        if not self.cancelled:
            reached |= set(self.edges_requested)
        for e in sorted(reached):
            rs = by_edge.get(e, [])
            tol = rs[0].tolerance if rs else 0.0
            expected = self.expected_uses.get(e, len(rs))
            uses = [(r.verdict, r.lower, r.upper) for r in rs]
            partial = bool(rs) and len(rs) < expected
            if partial:
                uses.append(("uncertain", 0.0, float("inf")))
            verdict = classify_edge(tol, uses,
                                    self.params.get("loose_factor", LOOSE_FACTOR),
                                    self.params.get("loose_floor", LOOSE_FLOOR),
                                    self.params.get("coarse_min", COARSE_FLOOR))
            worst = max(rs, key=lambda r: r.lower) if rs else None
            out[e] = {"edge": e, "tolerance": tol, "verdict": verdict,
                      "lower": max((r.lower for r in rs), default=0.0),
                      "upper": max((r.upper for r in rs), default=0.0),
                      "faces": [r.face for r in rs], "worst_face": worst.face if worst else None,
                      "status": ",".join(sorted({r.status_name for r in rs})),
                      "measured": len(rs), "expected": expected, "partial": partial}
        self._edge_rows = out
        return out

    def edge_verdicts(self):
        return {e: row["verdict"] for e, row in self.edge_rows().items()}

    def counts(self):
        out = {v: 0 for v in VERDICTS}
        for v in self.edge_verdicts().values():
            out[v] += 1
        return out

    def edges_with(self, *verdicts):
        return sorted(e for e, v in self.edge_verdicts().items() if v in verdicts)


class Plan:
    def __init__(self, n_edges, n_uses, est_seconds, warn):
        self.n_edges, self.n_uses, self.est_seconds, self.warn = n_edges, n_uses, est_seconds, warn

    def __repr__(self):
        return "Plan(edges=%d, uses=%d, ~%.1fs, warn=%s)" % (self.n_edges, self.n_uses, self.est_seconds, self.warn)


def shape_bytes(shape):
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".brepbin", prefix="hd_edgetol_")
    os.close(fd)
    try:
        shape.exportBinary(path)
        with open(path, "rb") as fh:
            data = fh.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if not data:
        raise EdgeToleranceError("the shape could not be exported for the check")
    return data


class Certifier:
    def __init__(self, shape):
        lib = _load()
        self._lib = lib
        self._shape = shape
        if shape is None or shape.isNull():
            raise EdgeToleranceError("no shape to check")
        data = shape_bytes(shape)
        err = ctypes.create_string_buffer(512)
        handle = lib.gcbw_open(data, len(data), 1, err, len(err))
        if not handle:
            raise EdgeToleranceError("cannot read the shape: %s" % err.value.decode("utf-8", "replace"))
        self._h = ctypes.c_void_p(handle)
        self.n_edges = lib.gcbw_nedges(self._h)
        self.n_faces = lib.gcbw_nfaces(self._h)
        if self.n_edges != len(shape.Edges) or self.n_faces != len(shape.Faces):
            self.close()
            raise EdgeToleranceError("the exported shape has %d edges and %d faces, the shape has %d and %d"
                                     % (self.n_edges, self.n_faces, len(shape.Edges), len(shape.Faces)))

    def close(self):
        if getattr(self, "_h", None):
            self._lib.gcbw_close(self._h)
            self._h = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def uses_of(self, edge):
        first, count = ctypes.c_int(), ctypes.c_int()
        if self._lib.gcbw_edge_uses(self._h, edge, ctypes.byref(first), ctypes.byref(count)):
            raise EdgeToleranceError("Edge%d is not in the shape" % edge)
        return list(range(first.value, first.value + count.value))

    def plan(self, edges=None):
        edges = self._edges(edges)
        n = sum(len(self.uses_of(e)) for e in edges)
        est = n * EST_MS_PER_USE / 1000.0
        return Plan(len(edges), n, est, n > WARN_USES)

    def _edges(self, edges):
        if edges is None:
            return list(range(1, self.n_edges + 1))
        out = sorted({int(e) for e in edges})
        for e in out:
            if e < 1 or e > self.n_edges:
                raise EdgeToleranceError("Edge%d is not in the shape (it has %d edges)" % (e, self.n_edges))
        return out

    def _use(self, use):
        info = _Use()
        if self._lib.gcbw_use_info(self._h, use, ctypes.byref(info)):
            raise EdgeToleranceError("use %d is not readable" % use)
        return info

    def _check_numbering(self, info):
        edge = self._shape.getElement("Edge%d" % info.edge)
        if info.hasCurve3d:
            p = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
        else:
            p = edge.Vertexes[0].Point
        q = info.mid
        if max(abs(p.x - q[0]), abs(p.y - q[1]), abs(p.z - q[2])) > 1e-6 * (1.0 + abs(p.x) + abs(p.y) + abs(p.z)):
            raise EdgeToleranceError("Edge%d numbering differs between FreeCAD and the check; nothing was "
                                     "reported for it" % info.edge)

    def _measure(self, use, tolerance, ladder, stop=None):
        res = _Result()
        rungs, capped, last = 0, False, (None, 0)
        prev_ms, prev_bounds, prev_frac = 0.0, 0, None
        for factor, bounds in ladder:
            frac = 0.1 if factor is None else float(factor)
            if rungs:
                if res.status == STATUS_BUDGET and bounds <= prev_bounds:
                    continue
                if res.status == STATUS_DONE and frac >= prev_frac:
                    continue
                if bounds > prev_bounds and prev_ms * bounds / prev_bounds > ESCALATE_MAX_MS:
                    capped = True
                    continue
                if stop is not None and stop():
                    break
            abs_tol = -1.0 if factor is None else float(factor) * tolerance
            self._lib.gcbw_measure(self._h, use, abs_tol, int(bounds), ctypes.byref(res))
            rungs += 1
            last = (abs_tol, int(bounds))
            prev_ms, prev_bounds, prev_frac = max(res.ms, 1e-3), int(bounds), frac
            if res.status not in (STATUS_DONE, STATUS_BUDGET) or classify(
                    tolerance, res.lower, res.upper, res.status) != "uncertain":
                break
        return res, rungs, last, capped

    def run(self, edges=None, abs_tol=None, max_bounds=None, progress=None, loose_factor=None,
            loose_floor=None, coarse_rel=None, coarse_floor=None, ladder=None):
        pol = policy()
        loose_factor = pol["loose_factor"] if loose_factor is None else loose_factor
        loose_floor = pol["loose_floor"] if loose_floor is None else loose_floor
        coarse_rel = pol["coarse_rel"] if coarse_rel is None else coarse_rel
        coarse_floor = pol["coarse_floor"] if coarse_floor is None else coarse_floor
        if ladder is None:
            ladder = DEFAULT_LADDER if max_bounds is None else ((None, int(max_bounds)),)
        edges = self._edges(edges)
        per_edge = {e: self.uses_of(e) for e in edges}
        uses = [u for e in edges for u in per_edge[e]]
        total = len(uses)
        diag = self._shape.BoundBox.DiagonalLength
        coarse_min = max(coarse_floor, coarse_rel * diag)
        rows = []
        t0 = time.time()
        cancelled = False
        for k, u in enumerate(uses):
            info = self._use(u)
            self._check_numbering(info)
            flag = []

            def stop(k=k, flag=flag):
                if progress is not None and progress(k, total, None) is False:
                    flag.append(1)
                    return True
                return False

            if abs_tol is not None:
                use_ladder = tuple((float(abs_tol) / info.tolerance if info.tolerance > 0 else None, b)
                                   for _f, b in ladder)
            else:
                use_ladder = ladder
            res, rungs, last, capped = self._measure(u, info.tolerance, use_ladder, stop)
            row = Row()
            row.edge, row.face = info.edge, info.face
            row.tolerance = info.tolerance
            row.lower, row.upper, row.param = res.lower, res.upper, res.param
            row.status = res.status
            row.status_name = STATUS_NAMES.get(res.status, str(res.status))
            row.nb_bounds, row.nb_pcurves, row.worst_pcurve = res.nbBounds, res.nbPCurves, res.worstPCurve
            row.degenerate = bool(info.isDegenerate or res.isDegenerate)
            row.same_parameter = bool(info.sameParameter)
            row.ms = res.ms
            row.first, row.last = info.first, info.last
            row.rungs, row.max_bounds = rungs, last[1]
            row.abs_tol = last[0] if last[0] and last[0] > 0 else 0.1 * info.tolerance
            row.capped = capped
            row.verdict = classify(row.tolerance, row.lower, row.upper, row.status, row.same_parameter)
            rows.append(row)
            if flag:
                cancelled = True
                break
            if progress is not None and progress(k + 1, total, row) is False:
                cancelled = k + 1 < total
                break
        return Report(rows, edges, cancelled, time.time() - t0,
                      {"abs_tol": abs_tol, "max_bounds": max_bounds, "ladder": tuple(ladder),
                       "loose_factor": loose_factor, "loose_floor": loose_floor, "coarse_min": coarse_min,
                       "coarse_rel": coarse_rel, "coarse_floor": coarse_floor, "diagonal": diag},
                      {e: len(v) for e, v in per_edge.items()})


def check(shape, edges=None, **kwargs):
    with Certifier(shape) as c:
        return c.run(edges, **kwargs)


VERDICT_TEXT = {
    "exceeds": "tolerance too small (proven)",
    "uncertain": "could not be proven",
    "no_pcurve": "no p-curve on the face",
    "not_same_parameter": "SameParameter = False, not checked",
    "coarse": "large gap within the tolerance",
    "loose": "tolerance too loose",
    "ok": "ok",
    "no_face": "free edge, nothing to check",
}

OFFENDING = ("exceeds", "uncertain", "no_pcurve", "not_same_parameter", "coarse", "loose")


def _num(x):
    return "inf" if x == float("inf") else "%.3g" % x


def policy_line(report):
    p = report.params
    if "coarse_min" not in p:
        return ""
    return ("  report thresholds (setting Mod/HybridDesign/EdgeTolerance): 'large gap' from %s mm "
            "(%s of the diagonal %.1f mm, at least %s), 'tolerance too loose' when the tolerance > %s x the upper "
            "bound and > %s"
            % (_num(p["coarse_min"]), _num(p.get("coarse_rel", COARSE_REL)), p.get("diagonal", 0.0),
               _num(p.get("coarse_floor", COARSE_FLOOR)), _num(p["loose_factor"]), _num(p["loose_floor"])))


def summary_lines(report, label="", max_rows=30):
    counts = report.counts()
    erows = report.edge_rows()
    head = "Check Edge Tolerances%s: %d edges, %d face uses, %.2f s" % (
        (" (%s)" % label) if label else "", len(erows), len(report.rows), report.seconds)
    if report.cancelled:
        not_reached = len(report.edges_requested) - len(erows)
        partial = sum(1 for r in erows.values() if r["partial"])
        head += " - CANCELLED: %d edges not checked, %d checked in part (counted as 'could not be proven')" % (
            not_reached, partial)
    lines = [head]
    bad = [(v, n) for v, n in counts.items() if n and v != "no_face"]
    lines.append("  " + ", ".join("%s: %d" % (VERDICT_TEXT[v], n) for v, n in bad) if bad else "  no edges")
    esc = sum(1 for r in report.rows if r.rungs > 1)
    if esc:
        lines.append("  budget raised for face uses: %d (steps %s)" % (
            esc, " -> ".join("%s" % b for _f, b in report.params.get("ladder", ()))))
    pl = policy_line(report)
    if pl:
        lines.append(pl)
    rows = [r for r in erows.values() if r["verdict"] in OFFENDING]
    rows.sort(key=lambda r: (_SEVERITY[r["verdict"]], -r["lower"], r["edge"]))
    by_edge = {}
    for r in report.rows:
        by_edge.setdefault(r.edge, []).append(r)
    for r in rows[:max_rows]:
        note = ""
        if r["partial"]:
            note = " [%d of %d faces checked]" % (r["measured"], r["expected"])
        elif r["verdict"] == "uncertain":
            why = sorted({("budget used up" if x.status == STATUS_BUDGET else
                           "the tolerance equals the gap to within %s" % _num(x.abs_tol / x.tolerance)
                           if x.status == STATUS_DONE and x.abs_tol and x.tolerance > 0 else x.status_name)
                          for x in by_edge.get(r["edge"], []) if x.verdict == "uncertain"})
            note = " [%s]" % "; ".join(why) if why else ""
        lines.append("  Edge%d: tolerance %s, gap within [%s, %s] (face Face%s) - %s%s"
                     % (r["edge"], _num(r["tolerance"]), _num(r["lower"]), _num(r["upper"]), r["worst_face"],
                        VERDICT_TEXT[r["verdict"]], note))
    if len(rows) > max_rows:
        lines.append("  ... and %d more (the full list: Report.edge_rows())" % (len(rows) - max_rows))
    if not rows and not report.cancelled:
        lines.append("  every checked edge's tolerance is confirmed")
    return lines
