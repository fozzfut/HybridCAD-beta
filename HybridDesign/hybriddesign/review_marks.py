# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Marks of a review task: pins on elements, strokes drawn on the part, tasks by colour, what the agent reads."""
import math

COLORS = (0xff4d4d, 0xffb020, 0x52c47a, 0x4dd2ff, 0xb57cff, 0xff6fd0)
WIDTHS = (1, 8)
DEFAULT_WIDTH = 3

CLOSED_GAP = 0.2
CIRCLE_SPREAD = 0.12
RECT_SURE = 0.88
RECT_FILL = 0.72
LINE_CHORD = 0.97


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(_dot(a, a))
    if n == 0.0:
        raise ValueError("a zero vector has no direction")
    return (a[0] / n, a[1] / n, a[2] / n)


def plane_basis(origin, normal):
    n = _unit(tuple(float(x) for x in normal))
    helper = (0.0, 1.0, 0.0) if abs(n[1]) < 0.9 else (1.0, 0.0, 0.0)
    u = _unit(_cross(helper, n))
    v = _unit(_cross(n, u))
    return {"o": tuple(float(x) for x in origin), "n": n, "u": u, "v": v}


def to_plane(points3, basis):
    o, u, v = basis["o"], basis["u"], basis["v"]
    out = []
    for p in points3:
        r = _sub(p, o)
        out.append((_dot(r, u), _dot(r, v)))
    return out


def _length(P):
    return sum(math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1]) for i in range(1, len(P)))


def _area(P):
    a = 0.0
    for i in range(len(P)):
        j = (i + 1) % len(P)
        a += P[i][0] * P[j][1] - P[j][0] * P[i][1]
    return abs(a) / 2.0


def _smallest_box(P, cx, cy):
    def box(a):
        ca, sa = math.cos(a), math.sin(a)
        xs = [(x - cx) * ca + (y - cy) * sa for x, y in P]
        ys = [-(x - cx) * sa + (y - cy) * ca for x, y in P]
        return max(xs) - min(xs), max(ys) - min(ys)

    best = None
    for deg in range(90):
        w, h = box(math.radians(deg))
        if best is None or w * h < best[0]:
            best = (w * h, deg)
    for k in range(-20, 21):
        deg = best[1] + k * 0.05
        w, h = box(math.radians(deg))
        if w * h < best[0]:
            best = (w * h, deg)
    w, h = box(math.radians(best[1]))
    return w, h, math.radians(best[1])


def _mm(x):
    return "%.0f" % x


def recognise(points2):
    P = [(float(x), float(y)) for x, y in points2]
    if len(P) < 2:
        return {"kind": "dot", "closed": False, "centre": list(P[0]) if P else [0.0, 0.0], "say": "dot"}
    length = _length(P)
    gap = math.hypot(P[0][0] - P[-1][0], P[0][1] - P[-1][1])
    ring = P[:-1] if gap < 1e-12 else P
    cx = sum(q[0] for q in ring) / len(ring)
    cy = sum(q[1] for q in ring) / len(ring)
    out = {"centre": [cx, cy], "closed": length > 0 and gap < CLOSED_GAP * length}
    if not out["closed"]:
        chord = gap
        if length > 0 and chord / length > LINE_CHORD:
            out.update(kind="line", length=chord, say="line ≈%s mm" % _mm(chord))
        else:
            out.update(kind="curve", length=length, say="curve ≈%s mm" % _mm(length))
        return out
    area = _area(ring)
    w, h, angle = _smallest_box(ring, cx, cy)
    fill = area / (w * h) if w * h > 0 else 0.0
    radii = [math.hypot(q[0] - cx, q[1] - cy) for q in ring]
    rm = sum(radii) / len(radii)
    sd = math.sqrt(sum((r - rm) ** 2 for r in radii) / len(radii))
    if fill > RECT_SURE:
        kind = "rect"
    elif rm > 0 and sd / rm < CIRCLE_SPREAD:
        kind = "circle"
    elif fill > RECT_FILL:
        kind = "rect"
    else:
        kind = "contour"
    if kind == "circle":
        out.update(kind="circle", r=rm, say="circle Ø%s mm" % _mm(2 * rm))
    elif kind == "rect":
        out.update(kind="rect", w=w, h=h, angle=angle, say="rectangle ≈%s×%s mm" % (_mm(w), _mm(h)))
    else:
        out.update(kind="contour", area=area, say="closed contour ≈%s mm²" % _mm(area))
    return out


def _p3(p):
    return tuple(float(x) for x in p)


def _where(faces, air):
    return ((" on " + ", ".join(faces)) if faces else "") + (" (runs off the part)" if air else "")


class Stroke(object):
    def __init__(self, points, plane, width_px, color, faces, air, shape):
        self.points = [_p3(p) for p in points]
        self.plane = (_p3(plane[0]), _p3(plane[1]))
        self.width_px = int(width_px)
        self.color = int(color)
        self.faces = list(faces)
        self.air = bool(air)
        self.shape = shape

    @classmethod
    def from_points(cls, points, plane, width_px, color, faces, air):
        shape = recognise(to_plane([_p3(p) for p in points], plane_basis(*plane)))
        shape["say"] += _where(faces, air)
        return cls(points, plane, width_px, color, faces, air, shape)

    def to_json(self):
        return {"points": [list(p) for p in self.points], "plane": {"origin": list(self.plane[0]),
                                                                    "normal": list(self.plane[1])},
                "width_px": self.width_px, "color": self.color, "faces": list(self.faces), "air": self.air,
                "shape": dict(self.shape)}

    @classmethod
    def from_json(cls, d):
        shape = dict(d["shape"])
        if any(0x400 <= ord(c) <= 0x4ff for c in shape.get("say", "")):
            read = recognise(to_plane([_p3(p) for p in d["points"]], plane_basis(d["plane"]["origin"], d["plane"]["normal"])))
            shape["say"] = read["say"] + _where(d.get("faces", []), d.get("air", False))
        return cls(d["points"], (d["plane"]["origin"], d["plane"]["normal"]), d["width_px"], d["color"],
                   d.get("faces", []), d.get("air", False), shape)


class Task(object):
    def __init__(self, color, no, text="", strokes=None):
        self.color = int(color)
        self.no = int(no)
        self.text = text
        self.strokes = list(strokes or [])

    def to_json(self):
        return {"no": self.no, "color": self.color, "text": self.text, "strokes": [s.to_json() for s in self.strokes]}

    @classmethod
    def from_json(cls, d):
        return cls(d["color"], d["no"], d.get("text", ""), [Stroke.from_json(s) for s in d.get("strokes", [])])


class ElementNote(object):
    def __init__(self, elements, anchor, text, no):
        self.elements = list(elements)
        self.anchor = _p3(anchor)
        self.text = text
        self.no = int(no)

    def where(self):
        return ", ".join(self.elements) or "the whole part"

    def to_json(self):
        return {"no": self.no, "elements": list(self.elements), "anchor": list(self.anchor), "text": self.text}

    @classmethod
    def from_json(cls, d):
        return cls(d["elements"], d["anchor"], d.get("text", ""), d["no"])


class MarkSet(object):
    VERSION = 1

    def __init__(self, part, tasks=None, notes=None):
        self.part = dict(part or {})
        self.tasks = list(tasks or [])
        self.notes = list(notes or [])

    def add_stroke(self, stroke):
        for t in self.tasks:
            if t.color == stroke.color:
                t.strokes.append(stroke)
                return t
        t = Task(stroke.color, max([x.no for x in self.tasks] + [0]) + 1, strokes=[stroke])
        self.tasks.append(t)
        return t

    def remove_stroke(self, task, stroke):
        task.strokes.remove(stroke)
        if not task.strokes:
            self.tasks.remove(task)

    def add_note(self, elements, anchor, text):
        n = ElementNote(elements, anchor, text, max([x.no for x in self.notes] + [0]) + 1)
        self.notes.append(n)
        return n

    def to_json(self):
        return {"version": self.VERSION, "part": dict(self.part), "tasks": [t.to_json() for t in self.tasks],
                "notes": [n.to_json() for n in self.notes]}

    @classmethod
    def from_json(cls, d):
        return cls(d.get("part", {}), [Task.from_json(t) for t in d.get("tasks", [])],
                   [ElementNote.from_json(n) for n in d.get("notes", [])])


def _apply(matrix, points3):
    from FreeCAD import Base
    out = []
    for p in points3:
        q = matrix.multVec(Base.Vector(*_p3(p)))
        out.append((q.x, q.y, q.z))
    return out


def to_local(points3, placement_matrix):
    return _apply(placement_matrix.inverse(), points3)


def to_world(points3, placement_matrix):
    return _apply(placement_matrix, points3)
