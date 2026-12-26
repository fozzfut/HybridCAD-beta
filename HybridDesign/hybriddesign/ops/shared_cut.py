# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A Cut through a part that the assembly shows at several places: one pocket, or parts of their own."""
import FreeCAD as App
import Part

from hybriddesign.ops import geometry, placed

TOL = 1e-4

SAME, SPLIT, KEEP, SINGLE = "same", "split", "keep", "single"


class Place(object):
    __slots__ = ("target", "occurrence", "hit", "profile_here", "key", "fixed")

    def __init__(self, target, occurrence, hit, profile_here=False, fixed=False):
        self.fixed = fixed
        self.target = target
        self.occurrence = occurrence
        self.hit = hit
        self.profile_here = profile_here
        self.key = None

    @property
    def frame(self):
        return self.target.frame if placed.is_placed(self.target) else App.Placement()


class Group(object):
    def __init__(self, body, places, elsewhere=0):
        self.body = body
        self.places = places
        self.elsewhere = elsewhere
        self.carried = None
        self.kind = SINGLE
        self.sets = [places]
        self.same_cut = None

    @property
    def hits(self):
        return [p for p in self.places if p.hit]

    def copies(self):
        return self.sets[1:] if self.kind == SPLIT else []

    def independent(self):
        return self.copies() + ([[self.carried]] if self.kind == SPLIT and self.carried is not None else [])

    def text(self):
        n, k = len(self.places) + self.elsewhere, len(self.hits)
        label = self.body.Label
        if self.kind == SAME:
            return "%s ×%d: the same cut in the part at every place → one pocket" % (label, n)
        if self.kind == KEEP:
            return "%s ×%d: one part kept → every place gets every hole" % (label, n)
        if self.kind == SPLIT:
            moved = sum(len(s) for s in self.independent())
            what = "cuts differ" if k > 1 and not self.same_cut else "cut at %d of its %d places" % (k, n)
            return ("%s ×%d: %s → %d place%s become%s an independent copy"
                    % (label, n, what, moved, "" if moved == 1 else "s", "s" if moved == 1 else ""))
        return label


def part_tool(tool, place, body_box):
    local = tool.copy()
    local.transformShape(place.frame.inverse().toMatrix(), False, False)
    box = App.BoundBox(body_box)
    if not box.intersect(local.BoundBox):
        return None
    clip = local.common(Part.makeBox(box.XLength, box.YLength, box.ZLength, App.Vector(box.XMin, box.YMin, box.ZMin)))
    return clip if clip.Volume > TOL ** 3 else None


def same_shape(a, b, tol=TOL):
    if a is None or b is None:
        return a is None and b is None
    if abs(a.Volume - b.Volume) > tol * max(a.Area, b.Area):
        return False
    return (a.cut(b).Volume <= tol * a.Area) and (b.cut(a).Volume <= tol * b.Area)


def decide(body, places, tool, taper=0.0, keep=False, clips=None, elsewhere=0):
    steps = decide_steps(body, places, tool, taper, keep, clips, elsewhere)
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


def decide_steps(body, places, tool, taper=0.0, keep=False, clips=None, elsewhere=0):
    g = Group(body, places, elsewhere)
    hits = g.hits
    if not hits or (len(places) < 2 and not elsewhere):
        g.kind = SINGLE
        return g

    classes = []
    if len(hits) == 1:
        classes = [hits]
        g.same_cut = True
    elif abs(float(taper or 0.0)) > 1e-9 or tool is None:
        classes = [[h] for h in hits]
        g.same_cut = False
    else:
        bkey = ("box", body.Document.Name, body.Name)
        box = clips.get(bkey) if clips is not None else None
        if box is None:
            box = geometry.global_shape(body).optimalBoundingBox(False, False)
            if clips is not None:
                clips[bkey] = box
            yield None
        tools = []
        for h in hits:
            ck = getattr(h, "key", None)
            if clips is not None and ck is not None and ck in clips:
                t = clips[ck]
            else:
                t = part_tool(tool, h, box)
                if clips is not None and ck is not None:
                    clips[ck] = t
                yield None
            for cls, ref in zip(classes, tools):
                pair = ("same", ck, getattr(cls[0], "key", None))
                if clips is not None and None not in pair and pair in clips:
                    same = clips[pair]
                else:
                    same = same_shape(t, ref)
                    if clips is not None and None not in pair:
                        clips[pair] = same
                    yield None
                if same:
                    cls.append(h)
                    break
            else:
                classes.append([h])
                tools.append(t)
        g.same_cut = len(classes) == 1
    untouched = [p for p in places if not p.hit]
    if g.same_cut and not untouched and not elsewhere:
        g.kind = SAME
        g.sets = [places]
        return g
    if keep:
        g.kind = KEEP
        g.sets = [places]
        return g
    g.kind = SPLIT
    if elsewhere:
        g.carried = next((p for p in hits if p.profile_here), None)
        rest = [[p for p in c if p is not g.carried] for c in classes]
        g.sets = [untouched] + [c for c in rest if c]
        return g
    sets = classes + ([untouched] if untouched else [])

    first = next((s for s in sets if any(p.fixed for p in s)), None)
    if first is None:
        first = next((s for s in sets if any(p.profile_here for p in s)), None)
    if first is None:
        first = untouched if untouched else sets[0]
    g.sets = [first] + [s for s in sets if s is not first]
    return g


def targets_after(groups, targets):
    out = []
    for t in targets:
        body = placed.body_of(t)
        g = next((g for g in groups if g.body is body), None)
        if g is not None and g.kind == SAME and any(placed.body_of(o) is body for o in out):
            continue
        out.append(t)
    return out
