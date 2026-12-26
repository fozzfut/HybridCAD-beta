# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a thread is called on a sheet: called() that of a PartDesign::Hole, of_coils() one that is modelled turn by turn (coils.py)."""
import math
import re


COARSE = {"M1": 0.25, "M1.1": 0.25, "M1.2": 0.25, "M1.4": 0.3, "M1.6": 0.35, "M1.8": 0.35, "M2": 0.4, "M2.2": 0.45, "M2.5": 0.45, "M3": 0.5,
          "M3.5": 0.6, "M4": 0.7, "M4.5": 0.75, "M5": 0.8, "M6": 1.0, "M7": 1.0, "M8": 1.25, "M9": 1.25, "M10": 1.5, "M11": 1.5, "M12": 1.75,
          "M14": 2.0, "M16": 2.0, "M18": 2.5, "M20": 2.5, "M22": 2.5, "M24": 3.0, "M27": 3.0, "M30": 3.5, "M33": 3.5, "M36": 4.0, "M39": 4.0,
          "M42": 4.5, "M45": 4.5, "M48": 5.0, "M52": 5.0, "M56": 5.5, "M60": 5.5, "M64": 6.0, "M68": 6.0}


CLASSES = ("4H", "5G", "5H", "6G", "6H", "7G", "7H", "8G", "8H")


_INCH = {
    "UNC": "#1 64, #2 56, #3 48, #4 40, #5 40, #6 32, #8 32, #10 24, #12 24, 1/4 20, 5/16 18, 3/8 16, 7/16 14, 1/2 13, 9/16 12, 5/8 11, 3/4 10, "
           "7/8 9, 1 8, 1 1/8 7, 1 1/4 7, 1 3/8 6, 1 1/2 6, 1 3/4 5, 2 4,5, 2 1/4 4,5, 2 1/2 4, 2 3/4 4, 3 4, 3 1/4 4, 3 1/2 4, 3 3/4 4, 4 4",
    "UNF": "#0 80, #1 72, #2 64, #3 56, #4 48, #5 44, #6 40, #8 36, #10 32, #12 28, 1/4 28, 5/16 24, 3/8 24, 7/16 20, 1/2 20, 9/16 18, 5/8 18, "
           "3/4 16, 7/8 14, 1 12, 1 1/8 12, 1 1/4 12, 1 3/8 12, 1 1/2 12",
    "UNEF": "#12 32, 1/4 32, 5/16 32, 3/8 32, 7/16 28, 1/2 28, 9/16 24, 5/8 24, 11/16 24, 3/4 20, 13/16 20, 7/8 20, 15/16 20, 1 20, 1 1/16 18, "
            "1 1/8 18, 1 1/4 18, 1 5/16 18, 1 3/8 18, 1 7/16 18, 1 1/2 18, 1 9/16 18, 1 5/8 18, 1 11/16 18",
    "NPT": "1/16 27, 1/8 27, 1/4 18, 3/8 18, 1/2 14, 3/4 14, 1 11,5, 1 1/4 11,5, 1 1/2 11,5, 2 11,5, 2 1/2 8, 3 8, 3 1/2 8, 4 8, 5 8, 6 8, 8 8, "
           "10 8, 12 8",
    "BSW": "1/8 40, 3/16 24, 1/4 20, 5/16 18, 3/8 16, 7/16 14, 1/2 12, 9/16 12, 5/8 11, 11/16 11, 3/4 10, 7/8 9, 1 8, 1 1/8 7, 1 1/4 7, 1 1/2 6, "
           "1 3/4 5, 2 4,5, 2 1/4 4, 2 1/2 4, 2 3/4 3,5, 3 3,5, 3 1/4 3,25, 3 1/2 3,25, 3 3/4 3, 4 3",
    "BSF": "3/16 32, 7/32 28, 1/4 26, 9/32 26, 5/16 22, 3/8 20, 7/16 18, 1/2 16, 9/16 16, 5/8 14, 11/16 14, 3/4 12, 7/8 11, 1 10, 1 1/8 9, "
           "1 1/4 9, 1 3/8 8, 1 1/2 8, 1 5/8 8, 1 3/4 7, 2 7, 2 1/4 6, 2 1/2 6, 2 3/4 6, 3 5, 3 1/4 5, 3 1/2 4,5, 3 3/4 4,5, 4 4,5, 4 1/4 4"}
_INCH = {kind: dict(row.rsplit(" ", 1) for row in re.split(r", (?=#|\d+ |\d+/)", rows)) for kind, rows in _INCH.items()}


def class_of(size, cls):
    return cls if cls in CLASSES else "6H" if float(size[1:]) > 1.5 else "5H"


def called(kind, size, cls=None, tapered=False, left=False):
    m = re.match(r"^(M[\d.]+)(?:x([\d.]+))?$", size)
    hand, cls = "LH" if left else "", "" if cls in (None, "None") else cls
    if m:
        size, pitch = m.group(1), float(m.group(2)) if m.group(2) else COARSE.get(m.group(1))
        return {"size": size, "pitch": pitch, "fine": bool(pitch) and abs(pitch - COARSE.get(size, 0.0)) > 1e-6,
                "cls": "-".join(t for t in (class_of(size, cls), hand) if t)}
    if kind == "BSP":
        return {"size": ("Rc" if tapered else "G") + size + hand, "pitch": None, "fine": False, "cls": ""}
    if kind in _INCH:
        turns = _INCH[kind].get(size)
        return {"size": "%s-%s %s" % (size, turns, kind) if turns else "%s %s" % (size, kind), "pitch": None, "fine": False,
                "cls": "-".join(t for t in (cls if kind[:2] == "UN" else "", hand) if t)}
    return {"size": size.upper(), "pitch": None, "fine": False, "cls": hand}


_PITCHES = (0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.6, 0.7, 0.75, 0.8, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 7.0, 8.0, 9.0, 10.0,
            12.0, 14.0, 16.0)

_PIPE = (("1/16", 7.723, 28), ("1/8", 9.728, 28), ("1/4", 13.157, 19), ("3/8", 16.662, 19), ("1/2", 20.955, 14), ("5/8", 22.911, 14), ("3/4", 26.441, 14),
         ("7/8", 30.201, 14), ("1", 33.249, 11), ("1 1/8", 37.897, 11), ("1 1/4", 41.910, 11), ("1 1/2", 47.803, 11), ("1 3/4", 53.746, 11), ("2", 59.614, 11),
         ("2 1/4", 65.710, 11), ("2 1/2", 75.184, 11), ("2 3/4", 81.534, 11), ("3", 87.884, 11), ("3 1/2", 100.330, 11), ("4", 113.030, 11))


def _inches(size):
    if size[0] == "#":
        return 25.4 * (0.06 + 0.013 * int(size[1:]))
    return 25.4 * sum(int(a) / int(b or 1) for a, _slash, b in (part.partition("/") for part in size.split()))


def of_coils(th, starts=1):
    pitch, inner, flank = th["pitch"] / starts, th["inner"], th["flank"]
    outer = 2 * (th["root"] if inner else th["crest"])
    low, high = -0.35 * pitch - 0.02, 0.35 * pitch + 0.02
    near = lambda d: low < outer - d < high
    hand = "LH" if th["left"] else ""
    even = next((p for p in _PITCHES if abs(p - pitch) < 0.01 * p), None)
    made = lambda size, nominal, cls="", pitch=None, fine=False, name=True: {
        "size": size, "pitch": pitch, "fine": fine, "cls": "-".join(t for t in (cls, hand) if t), "nominal": nominal, "name": name}
    if abs(flank - 27.5) < 3.5 and starts == 1:
        for size, d, turns in _PIPE:
            if abs(pitch * turns - 25.4) < 0.1 and abs(outer - d) < 0.35:
                return dict(made("G" + size + hand, d), cls="")
    if abs(flank - 30) < 5 and even and even <= 8:
        d = min([float(n) for n in range(max(math.floor(outer) - 1, 1), math.ceil(outer) + 2)] + [float(m[1:]) for m in COARSE], key=lambda d: abs(outer - d))
        if near(d):
            size, coarse = "M%g" % d, COARSE.get("M%g" % d)
            if starts > 1:
                return made(size + "×Ph%gP%g" % (even * starts, even), d, "6H" if inner else "6g")
            return made(size, d, "6H" if inner else "6g", even, even != coarse)
    if abs(flank - 30) < 5 and starts == 1:
        for kind in ("UNC", "UNF", "UNEF"):
            for size, turns in _INCH[kind].items():
                if abs(pitch * float(turns.replace(",", ".")) - 25.4) < 0.1 and near(_inches(size)):
                    return dict(called(kind, size, "2B" if inner else "2A", left=th["left"]), nominal=_inches(size), name=True)
    if abs(flank - 15) < 3 and even and near(round(outer)) and starts == 1:
        return made("Tr%g×%g" % (round(outer), even), float(round(outer)))
    return made("Ø%g" % round(outer, 2), round(outer, 3), pitch=round(pitch, 3), name=False)
