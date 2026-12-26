# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One drawing of a part, finished: drawn, looked at as printed, drawn again on another sheet while it is not clean, measured against the model."""
import math

from .eskd_draw import NO_FIT, PartDrawing
from .eskd_pdf import SCALES, ContentRuleError, Doc, scale_text

LAYOUT_RETRIES = 4
SHEETS_PASSES = 3


def releasable(report, doc):
    return bool(report.get("release_ok")) and not any(str(w).startswith("печать:") for w in doc.warnings)


def clean(report, doc):
    return releasable(report, doc) and not report.get("readability_soft")


def findings(report, doc):
    return ([str(w) for w in doc.warnings if str(w).startswith("печать:")] +
            [str(e) for e in report.get("errors") or []] + [str(e) for e in report.get("readability_soft") or []])


def _why(tried):
    reasons = tried["reasons"] or ["?"]
    return reasons[0] + (" (и ещё %d)" % (len(reasons) - 1) if len(reasons) > 1 else "")


def _fmt_ru(f):
    return str(f or "").replace("A", "А")


def retry_line(rec):
    rejected = ["лист %s, %s отвергнут — %s" % (_fmt_ru(x["format"]), x["scale"], _why(x)) for x in rec["rejected"]]
    took = "%s, %s" % (_fmt_ru(rec["format"]), rec["scale"])
    if rec["outcome"] == "next":
        tail = "принят %s" % took
    else:
        own = next((x for x in rec["tried"] if (x["format"], x["scale"]) == (rec["format"], rec["scale"])), None)
        tail = ("чистого листа нет — остаётся %s%s" % (took, (" с его находками: %s" % _why(own)) if own else "")
                if rec["outcome"] == "first" else
                "чистого листа нет — принят %s без ошибок, с тем, чего ГОСТ велит избегать «по возможности»: %s"
                % (took, _why(own) if own else "?"))
    line = "; ".join(rejected + [tail])
    return line[:1].upper() + line[1:] + "."


def _once(data, cfg_of, title, skip, meta):
    total = None
    for _pass in range(SHEETS_PASSES):
        cfg = cfg_of()
        if skip:
            cfg["_skip_fits"] = list(skip)
        if total:
            cfg["full"] = dict(cfg.get("full") or {}, sheets_total=total)
        doc = Doc(None, *meta)
        report = PartDrawing(data, cfg).render(doc, dict(title))
        doc.save()
        if not doc.sheet_counts or doc.sheet_counts[0] == doc.pages:
            return report, doc
        total = doc.pages
    raise ContentRuleError("в основной надписи листа 1 «Листов %d», а у чертежа %d листов после %d отрисовок "
                           "(ГОСТ Р 2.104-2023, графа 8) — число листов не сходится"
                           % (doc.sheet_counts[0], doc.pages, SHEETS_PASSES))


def _burden(tried):
    size = {"A4": 0, "A3": 0, "A2": 1, "A1": 2, "A0": 3}.get(tried["format"], 0)
    scale = next((a / b for a, b in SCALES if scale_text((a, b)) == tried["scale"]), 1)
    return len(tried["reasons"]) + 10 * size + 10 * math.log2(max(1, 1 / scale))


def draw(data, cfg_of, title, author=""):
    designation = title.get("designation", "")
    meta = ("%s %s" % (designation, title.get("name", "")), author)

    skip, rejected, drawn, outcome, first = [], [], [], None, None
    while True:
        report, doc = _once(data, cfg_of, title, skip, meta)
        scale = next((x for x in SCALES if scale_text(x) == report.get("scale")), None)
        if any(NO_FIT in str(w) for w in report.get("warnings") or []):
            outcome = "first" if skip else None
            break
        if clean(report, doc) or scale is None:
            outcome = "next" if skip else None
            break
        rejected.append({"format": report.get("format"), "scale": report.get("scale"), "reasons": findings(report, doc)})
        drawn.append((report, doc))
        if len(rejected) > LAYOUT_RETRIES:
            outcome = "first"
            break

        fmt, formats = report.get("format"), cfg_of()["formats"]
        skip += [(fmt, sc) for sc in SCALES if sc == scale or fmt != formats[-1] and sc[0] / sc[1] < min(1, scale[0] / scale[1])]
        if first is None:
            first = scale[0] / scale[1]
            skip += [(f, sc) for f in formats[formats.index(fmt) + 1:] for sc in SCALES
                     if sc[0] / sc[1] > max(first, 2 if f == "A3" else 1)]
    if outcome == "first":
        best = next((n for n, sheet in enumerate(drawn) if releasable(*sheet)), None)
        if best is not None:
            outcome = "releasable"
        else:
            best = min(range(len(drawn)), key=lambda n: _burden(rejected[n]))
        report, doc = drawn[best]
    from . import eskd_oracle
    oracle = eskd_oracle.check(data, report, doc.sheets, cfg_of(), designation)
    report["oracle"] = oracle
    if oracle["findings"]:
        report["release_ok"] = False
        report["errors"] = list(report.get("errors") or []) + eskd_oracle.gate_lines(oracle)
    if rejected:
        chosen = (report.get("format"), report.get("scale"))
        rec = {"tried": rejected, "rejected": [x for x in rejected if (x["format"], x["scale"]) != chosen],
               "outcome": outcome, "format": chosen[0], "scale": chosen[1]}
        report["layout_retries"] = rec
        report["notes"] = list(report.get("notes") or []) + [retry_line(rec)]
    report["pages"] = doc.pages
    report["formats"] = list(doc.formats)
    return report, doc
