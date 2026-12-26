# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A body whose result fell into pieces becomes one body per piece."""
import re

import FreeCAD as App
from hybriddesign import main_thread
import Part

from hybriddesign import HDError, log
from hybriddesign.ops import context, geometry, refusal, retry

FEATURE_TYPE = "PartDesign::FeaturePython"
KIND = "HDKeepSolid"
TOL = 1e-6


class Separated(object):
    __slots__ = ("kept", "bodies")

    def __init__(self, kept=None, bodies=None):
        self.kept = kept
        self.bodies = list(bodies or [])

    def __iter__(self):
        yield self.kept
        yield self.bodies

    def __repr__(self):
        return "Separated(kept=%s, bodies=%s)" % (getattr(self.kept, "Label", None),
                                                  [b.Label for b in self.bodies])


def solids_of(shape):
    if shape is None:
        return []
    try:
        if shape.isNull():
            return []
        return list(shape.Solids)
    except Exception:
        return []


THIN = 1e-4


def thickness(solid):
    try:
        area = float(solid.Area)
        volume = abs(float(solid.Volume))
    except Exception:
        return None
    if area <= 0.0:
        return 0.0
    return 2.0 * volume / area


def negligible(solid):
    t = thickness(solid)
    return t is not None and t <= THIN


def unlocated(shape):
    copy = shape.copy()
    plc = copy.Placement
    if plc.isIdentity():
        return copy
    copy.Placement = App.Placement()
    copy.transformShape(plc.toMatrix(), True)
    return copy


def inner_point(solid):
    com = App.Vector(solid.CenterOfMass)
    try:
        if solid.isInside(com, TOL, False):
            return com
    except Exception:
        return com
    eps = max(solid.BoundBox.DiagonalLength * 1e-4, 1e-4)
    for face in solid.Faces:
        try:
            u0, u1, v0, v1 = face.ParameterRange
            u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
            p = face.valueAt(u, v)
            if not face.isInside(p, TOL, True):
                continue
            n = App.Vector(face.normalAt(u, v))
            for depth in (eps, 10 * eps, 100 * eps):
                q = App.Vector(p).sub(App.Vector(n).multiply(depth))
                if solid.isInside(q, TOL, False):
                    return q
        except Exception:
            continue
    return com


def pick_solid(solids, point):
    point = App.Vector(point)
    for index, solid in enumerate(solids):
        try:
            if solid.isInside(point, TOL, True):
                return index
        except Exception:
            continue
    vertex = Part.Vertex(point)

    def distance(index):
        try:
            return round(solids[index].distToShape(vertex)[0], 9)
        except Exception:
            return float("inf")

    return min(range(len(solids)), key=lambda i: (distance(i), i))


def _holding(solids, point):
    for index, solid in enumerate(solids):
        try:
            box = App.BoundBox(solid.BoundBox)
            box.enlarge(0.02 * box.DiagonalLength + TOL)
            if box.isInside(point) and solid.isInside(point, TOL, True):
                return index
        except Exception:
            continue
    return None


def assign(solids, points):
    points = [App.Vector(p) for p in points]
    held = [_holding(solids, p) for p in points]
    if None not in held and len(set(held)) == len(held):
        return held
    far = 1e12

    def way(row, column):
        if column >= len(solids):
            return far * 1e3 if row == 0 else far
        if held[row] == column:
            return 0.0
        try:
            return solids[column].distToShape(Part.Vertex(points[row]))[0]
        except Exception:
            return far / 10.0
    columns = max(len(solids), len(points))
    found = _least(len(points), columns, [[way(r, c) for c in range(columns)] for r in range(len(points))])
    return [c if c < len(solids) else None for c in found]


def _least(rows, columns, cost):
    u, v, match = [0.0] * (rows + 1), [0.0] * (columns + 1), [0] * (columns + 1)
    for row in range(1, rows + 1):
        match[0], at = row, 0
        least, before, done = [float("inf")] * (columns + 1), [0] * (columns + 1), [False] * (columns + 1)
        while match[at]:
            done[at], here, step, following = True, match[at], float("inf"), 0
            for c in range(1, columns + 1):
                if done[c]:
                    continue
                reduced = cost[here - 1][c - 1] - u[here] - v[c]
                if reduced < least[c]:
                    least[c], before[c] = reduced, at
                if least[c] < step:
                    step, following = least[c], c
            for c in range(columns + 1):
                if done[c]:
                    u[match[c]] += step
                    v[c] -= step
                else:
                    least[c] -= step
            at = following
        while at:
            match[at] = match[before[at]]
            at = before[at]
    out = [None] * rows
    for c in range(1, columns + 1):
        if match[c]:
            out[match[c] - 1] = c - 1
    return out


def grown_box(shape):
    box = App.BoundBox(shape.BoundBox)
    box.enlarge(0.02 * (box.XLength + box.YLength + box.ZLength) + TOL)
    return box


def rank_for_history(solids, previous=None, inside=False):
    from hybriddesign.ops import progress
    return progress.run_steps(rank_steps(solids, previous, inside))


def rank_steps(solids, previous=None, inside=False):
    if inside:
        previous_solids = solids_of(previous)
        ref = App.Vector(previous.CenterOfMass) if previous_solids and hasattr(previous, "CenterOfMass") else None

        def own(index):
            solid = solids[index]
            near = (App.Vector(solid.CenterOfMass) - ref).Length if ref is not None else 0.0
            volume = round(solid.Volume, 6)
            return (-volume, -volume, round(near, 6), index)

        return min(range(len(solids)), key=own)
        yield
    from hybriddesign.ops import progress
    prev_solids = solids_of(previous)
    ref = None
    if prev_solids:
        try:
            ref = App.Vector(previous.CenterOfMass) if hasattr(previous, "CenterOfMass") else None
        except Exception:
            ref = None
        if ref is None:
            ref = App.Vector(prev_solids[0].CenterOfMass)

    def overlap(solid):
        if not prev_solids:
            return 0.0
        try:
            if not grown_box(solid).intersect(grown_box(previous)):
                return 0.0
            return solid.common(previous).Volume
        except Exception:
            return 0.0

    shared = []
    for solid in solids:
        shared.append(overlap(solid))
        if prev_solids:
            yield progress.Pause("piece measured")

    def key(index):
        solid = solids[index]
        near = (App.Vector(solid.CenterOfMass) - ref).Length if ref is not None else 0.0
        return (-round(shared[index], 6), -round(solid.Volume, 6), round(near, 6), index)

    return min(range(len(solids)), key=key)


class PieceRefused(ValueError):
    pass


class PiecesJoined(PieceRefused):
    pass


class KeepSolid(object):
    def __init__(self, obj, source=None, point=None, whole=False, piece=False):
        self.ensure_properties(obj)
        obj.Proxy = self
        if source is not None:
            obj.Source = source
        if point is not None:
            obj.KeepPoint = App.Vector(point)
        obj.Whole = bool(whole)
        obj.Piece = bool(piece)

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Source" not in have:
            obj.addProperty("App::PropertyLink", "Source", "Pieces",
                            "Where the pieces come from; empty means the feature before this one")
        if "KeepPoint" not in have:
            obj.addProperty("App::PropertyVector", "KeepPoint", "Pieces",
                            "The piece containing this point (body coordinates), else the nearest, is kept")
        if "Whole" not in have:
            obj.addProperty("App::PropertyBool", "Whole", "Pieces", "Keep every piece of the source")
        if "Piece" not in have:
            obj.addProperty("App::PropertyBool", "Piece", "Pieces",
                            "A piece of another body: an error when the source is no longer in pieces")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Pieces", "Marks a HybridDesign piece")
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    @refusal.one_line(PieceRefused)
    def execute(self, obj):
        self._build(obj)

    def _build(self, obj):
        source = obj.Source if obj.Source is not None else obj.BaseFeature
        if source is None:
            if leftover_pending(obj):
                obj.Shape = Part.makeCompound([])
                return
            raise PieceRefused("there is no shape to take a piece of")
        shape = source.Shape
        pieces = solids_of(shape)
        if not pieces:
            raise PieceRefused("%s holds no solid" % source.Label)
        if getattr(obj, "Piece", False) and len(pieces) < 2:
            if _goes(obj):
                return
            origin = getattr(source, "BaseFeature", None) if source.TypeId == "PartDesign::FeatureBase" else None
            raise PiecesJoined("%s is one piece again, so this body has no piece of its own: undo the edit "
                               "that joined the pieces, or delete this body" % getattr(origin or source, "Label", "?"))
        if obj.Whole:
            obj.Shape = unlocated(pieces[0]) if len(pieces) == 1 else Part.makeCompound([p.copy() for p in pieces])
            return
        points, mine = [], None
        for taker in takers(obj):
            point = App.Vector(taker.KeepPoint)
            at = next((i for i, p in enumerate(points) if (p - point).Length < TOL), None)
            if at is None:
                points.append(point)
                at = len(points) - 1
            mine = at if taker is obj else mine
        index = pick_solid(pieces, obj.KeepPoint) if len(points) < 2 else assign(pieces, points)[mine]
        if index is None and _goes(obj):
            return
        if index is None:
            raise PiecesJoined("%s is in %d pieces now, one for each of the other bodies: undo the edit that joined "
                               "them, or delete this body" % (getattr(source, "Label", "?"), len(pieces)))
        obj.Shape = unlocated(pieces[index])

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_keep_solid(obj):
    return getattr(obj, "HDKind", "") == KIND


def error_of(obj):
    try:
        if "Invalid" in obj.State or "Error" in obj.State:
            return obj.getStatusString()
    except Exception:
        pass
    return ""


def piece_label(doc, label):
    match = re.match(r"^(.*) \((\d+)\)$", label or "")
    base = match.group(1) if match else (label or "Body")
    used = set(o.Label for o in doc.Objects)
    number = 2
    while "%s (%d)" % (base, number) in used:
        number += 1
    return "%s (%d)" % (base, number)


def piece_hint(label, source_label, feature_label):
    match = re.match(r"^.* \((\d+)\)$", label or "")
    number = match.group(1) if match else "?"
    return "%s piece %s, left by %s: Delete or Remove it if it is not needed" % (source_label, number, feature_label)


def _set_visible(obj, shown):
    try:
        obj.Visibility = shown
    except Exception:
        pass


def _remove_created(doc, before):
    for name in reversed([o.Name for o in doc.Objects if o.Name not in before]):
        try:
            if doc.getObject(name) is not None:
                doc.removeObject(name)
        except Exception as exc:
            log("could not remove %s: %s" % (name, exc))


def active_state(doc):
    return context.view_body(doc), context._active_obj(doc, "part")


def restore_active(doc, state):
    body, part = state
    if body is not None and body.Document is doc:
        context.set_active_body(body)
    elif body is None:
        context._set_active_obj(doc, "pdbody", None)
    if part is not None and context.is_container(part) and part.Document is doc:
        context._set_active_obj(doc, "part", part)


def attach_view(feature):
    if not App.GuiUp:
        return False
    try:
        from hybriddesign.gui import feature_view
        return feature_view.attach(feature)
    except Exception as exc:
        log("view provider not attached to %s: %s" % (getattr(feature, "Label", feature), exc))
        return False


LINK_TYPE = "App::Link"


BOOK = [None]


def _book(doc, part):
    hook = BOOK[0]
    if hook is None:
        return False
    try:
        return bool(hook(doc, part))
    except Exception as exc:
        log("%s was not booked into the operation's step: %s" % (getattr(doc, "Label", doc), exc))
        return False


NOTE = [None]


def _note(link, target):
    hook = NOTE[0]
    if hook is None:
        return False
    try:
        return bool(hook(link, target))
    except Exception as exc:
        log("the link %s to %s was not noted for Undo: %s" % (getattr(link, "Label", link),
                                                               getattr(target, "Label", target), exc))
        return False


def _plain_link_target(link):
    try:
        if link.TypeId != LINK_TYPE or getattr(link, "ElementCount", 0):
            return None
        value = link.LinkedObject
        if isinstance(value, tuple):
            obj, subs = (value + (None,))[:2]
            if subs and any(subs if isinstance(subs, (list, tuple)) else [subs]):
                return None
            return obj
        return value
    except Exception:
        return None


def links_showing(body, docs=None):
    wanted = [body.Document] if docs is None else list(docs)
    out = []
    seen = set()
    level = [body]
    for _depth in range(16):
        nxt = []
        for target in level:
            for user in getattr(target, "InList", []) or []:
                try:
                    key = (user.Document.Name, user.Name)
                except Exception:
                    continue
                if key in seen or _plain_link_target(user) is not target:
                    continue
                seen.add(key)
                nxt.append(user)
                if any(user.Document is d for d in wanted):
                    out.append(user)
        if not nxt:
            break
        level = nxt
    return out


def shown_placement(link, body):
    target = _plain_link_target(link)
    if target is None:
        return App.Placement(link.Placement)
    inner = App.Placement(body.Placement) if target is body else shown_placement(target, body)
    if getattr(link, "LinkTransform", False):
        return App.Placement(link.Placement).multiply(inner)
    return App.Placement(link.Placement)


def documents_showing(body):
    out = [body.Document]
    every = [App.getDocument(n) for n in App.listDocuments()]
    for link in links_showing(body, every):
        if all(link.Document is not d for d in out):
            out.append(link.Document)
    return out


def show_beside(source, bodies, docs=None):
    if docs is None:
        docs = documents_showing(source)
    made = []
    try:
        for link in links_showing(source, docs):
            doc = link.Document
            if doc is not source.Document:
                _book(doc, source.Document)
            parent = link.getParentGeoFeatureGroup()
            groups = [g for g in link.InList if g.TypeId == "App::DocumentObjectGroup" and link in (g.Group or [])]
            for nb in bodies:
                twin = doc.addObject(LINK_TYPE, "Link")
                made.append(twin)
                twin.LinkedObject = nb
                if doc is not nb.Document:
                    _note(twin, nb)
                direct = _plain_link_target(link) is source
                try:
                    twin.LinkTransform = bool(getattr(link, "LinkTransform", False)) if direct else False
                except Exception:
                    pass
                if getattr(twin, "LinkTransform", False):
                    twin.Placement = App.Placement(link.Placement)
                else:
                    twin.Placement = shown_placement(link, source).multiply(source.Placement.inverse()).multiply(
                        nb.Placement)
                twin.Label = nb.Label
                if parent is not None:
                    parent.addObject(twin)
                elif groups:
                    groups[0].addObject(twin)
                _set_visible(twin, bool(getattr(link, "Visibility", True)))
    except Exception:
        for twin in reversed(made):
            try:
                twin.Document.removeObject(twin.Name)
            except Exception:
                pass
        raise
    others = []
    for twin in made:
        if twin.Document is not source.Document and all(twin.Document is not d for d in others):
            others.append(twin.Document)
    for doc in others:
        doc.recompute()
    if made:
        log("%s: %s shown where %s is%s" % (source.Label, ", ".join(b.Label for b in bodies), source.Label,
                                            " (also in %s)" % ", ".join(d.Label for d in others) if others else ""))
    return made


def remove_links_showing(body):
    n = 0
    for doc in documents_showing(body):
        for link in links_showing(body, [doc]):
            if doc is not body.Document:
                _book(doc, body.Document)
                _note(link, body)
            doc.removeObject(link.Name)
            n += 1
    return n


def separate_solids(body, previous=None, *, keep=None, component=None, inside=False):
    from hybriddesign.ops import progress
    return progress.run_steps(separate_steps(body, previous, keep=keep, component=component, inside=inside))


def separate_steps(body, previous=None, *, keep=None, component=None, inside=False):
    from hybriddesign.ops import progress
    if not context.is_body(body):
        raise HDError("%s is not a body" % getattr(body, "Label", body))
    doc = body.Document
    tip = body.Tip
    pieces = solids_of(getattr(tip, "Shape", None)) if tip is not None else []
    if len(pieces) < 2:
        return Separated()
    progress.report("%s falls into %d pieces: every piece becomes a body" % (body.Label, len(pieces)))
    yield progress.Pause("pieces found")
    if previous is None:
        base = getattr(tip, "BaseFeature", None)
        previous = getattr(base, "Shape", None) if base is not None else None

    thin = set(i for i, s in enumerate(pieces) if negligible(s))
    if len(thin) == len(pieces):
        thin = set()
    real = [i for i in range(len(pieces)) if i not in thin]
    if keep is None:
        keep_index = real[(yield from rank_steps([pieces[i] for i in real], previous, inside))]
    else:
        keep_index = int(keep)
    if not 0 <= keep_index < len(pieces):
        raise HDError("There is no piece %d of %s" % (keep_index, body.Label))
    thin.discard(keep_index)
    for i in sorted(thin):
        log("separate %s: a piece of %.6f mm3 (%.3g mm thick on average, 2V/A) is no body - thinner than %g mm"
            % (body.Label, pieces[i].Volume, thickness(pieces[i]) or 0.0, THIN))
    parent = context.parent_container(body)
    if component is None:
        component = parent if context.is_container(parent) else context.component_of(body)

    from hybriddesign.ops import joints
    prev_active = active_state(doc)
    before = set(o.Name for o in doc.Objects)
    standing, gone = joints.standing_on(body), []
    made = []
    try:
        kept = context.new_feature(body, FEATURE_TYPE, "KeepSolid")
        KeepSolid(kept, point=inner_point(pieces[keep_index]))
        attach_view(kept)
        kept.Label = context.next_label(doc, "Separate")
        if body.Tip is not kept:
            body.Tip = kept
        for index, solid in enumerate(pieces):
            if index != keep_index and index not in thin:
                made.append(_piece_body(body, tip, solid, component))
        if standing and made:
            doc.recompute([kept] + made)
            gone = joints.go_with_pieces(standing, body, kept, made)
        doc.recompute()
        yield progress.Pause("pieces built")
        if not retry.feature_ok(kept) or len(solids_of(body.Shape)) != 1:
            raise HDError("%s could not keep one piece of %s" % (kept.Label, tip.Label))
        for nb in made:
            if len(solids_of(nb.Shape)) != 1 or not nb.Tip or not retry.feature_ok(nb.Tip):
                raise HDError("%s could not take its piece of %s" % (nb.Label, tip.Label))
        yield progress.Pause("pieces checked")
        shown = show_beside(body, made) if made else []
        yield progress.Pause("pieces linked")
    except Exception:
        if gone:
            body.Tip = tip
            doc.recompute([body])
            joints.come_back(gone)
        _remove_created(doc, before)
        try:
            if body.Tip is not tip:
                body.Tip = tip
        except Exception:
            pass
        doc.recompute()
        restore_active(doc, prev_active)
        raise

    context.reveal(kept)
    _set_visible(tip, False)
    for nb in made:
        _set_visible(nb, bool(getattr(body, "Visibility", True)) if shown else True)
        for obj in nb.Group:
            if obj.TypeId == "PartDesign::FeatureBase":
                _set_visible(obj, False)
        if nb.Tip is not None:
            context.reveal(nb.Tip, like=kept)
    restore_active(doc, prev_active)
    log("separate %s: %s keeps %.6f mm3, %s" % (tip.Label, body.Label, body.Shape.Volume,
                                               ", ".join("%s %.6f mm3" % (b.Label, b.Shape.Volume) for b in made)))
    return Separated(kept, made)


def _piece_body(body, feature, solid, component):
    doc, world = body.Document, geometry.global_placement(body)
    label = piece_label(doc, body.Label)
    nb = context.new_body_beside(body, label) if component is None else context.new_body(doc, component, label)
    nb.Label2 = piece_hint(nb.Label, body.Label, feature.Label)
    if component is None or component is context.parent_container(body):
        nb.Placement = App.Placement(body.Placement)
    else:
        nb.Placement = geometry.global_placement(component).inverse().multiply(world)
    clone = doc.addObject("PartDesign::FeatureBase", "Clone")
    _set_visible(clone, False)
    clone.BaseFeature = feature
    nb.Group = list(nb.Group) + [clone]
    nb.Tip = clone

    clone.Label = "%s of %s" % (feature.Label, nb.Label)
    piece = context.new_feature(nb, FEATURE_TYPE, "Piece")
    point = world.multVec(inner_point(solid))
    KeepSolid(piece, point=geometry.global_placement(nb).inverse().multVec(point), piece=True)
    attach_view(piece)
    piece.Label = context.next_label(doc, "Piece")
    if nb.Tip is not piece:
        nb.Tip = piece
    return nb


def _shares(feature, loose=()):
    pieces, everyone = solids_of(feature.Shape), _takers_of(feature)
    points = [App.Vector(t.KeepPoint) for t in everyone] + [inner_point(s) for s in loose]
    has = assign(pieces, points) if points and pieces else [None] * len(points)
    rest = [i for i, s in enumerate(pieces) if i not in has and not negligible(s)] if everyone else []
    return pieces, everyone, has[:len(everyone)], [i for i in rest if _holding(loose, inner_point(pieces[i])) is None]


def loose_pieces(feature):
    pieces, _takers, _has, rest = _shares(feature)
    return [pieces[i] for i in rest]


def settle(feature, loose=()):
    from hybriddesign.ops import delete
    body, doc = context.body_of(feature), feature.Document
    pieces, everyone, has, rest = _shares(feature, loose)
    if not everyone:
        doc.recompute()
        apart = len(pieces) > 1 and len(solids_of(body.Tip.Shape)) > 1
        return (separate_solids(body).bodies if apart else []), []
    for taker, index in zip(everyone, has):
        if index is not None:
            taker.KeepPoint = inner_point(pieces[index])
    surplus = [context.body_of(t) for t, index in zip(everyone, has) if index is None and getattr(t, "Piece", False)]
    for nb in surplus:
        clone, piece = piece_parts(nb)
        if any(o not in (clone, piece) and o.isDerivedFrom("PartDesign::Feature") for o in nb.Group):
            raise HDError("%s has no piece of its own any more, and there is work in it" % nb.Label,
                          "Delete that body first, or leave it a piece")
    gone = [nb.Label for nb in surplus]
    if surplus:
        delete.delete_bodies(surplus, transaction=False)
    return _give_bodies(feature, [pieces[i] for i in rest]), gone


def _give_bodies(feature, pieces):
    body, doc = context.body_of(feature), feature.Document
    followers = _followers(feature)
    component = context.parent_container(context.body_of(followers[0]) if followers else body)
    active = active_state(doc)
    made = [_piece_body(body, feature, piece, component if context.is_container(component) else None) for piece in pieces]
    doc.recompute()
    for nb in made:
        if len(solids_of(nb.Shape)) != 1 or not retry.feature_ok(nb.Tip):
            raise HDError("%s could not take its piece of %s" % (nb.Label, feature.Label))
    shown = show_beside(body, made) if made else []
    for nb in made:
        _set_visible(nb, bool(getattr(body, "Visibility", True)) if shown else True)
        context.reveal(nb.Tip, like=body.Tip)
    restore_active(doc, active)
    return made


_going = {}


def _goes(obj):
    doc, body = obj.Document, context.body_of(obj)
    if not _watcher or body is None or getattr(doc, "Transacting", False) or not doc.HasPendingTransaction:
        return False
    clone, piece = piece_parts(body)
    if piece is not obj or any(o not in (clone, piece) for o in body.Group):
        return False
    _going.setdefault(doc.Name, set()).add(obj.Name)
    return True


def _let_go(doc):
    from hybriddesign.ops import delete, joints
    pieces = [doc.getObject(name) for name in sorted(_going.pop(doc.Name, ()))]
    gone = []
    for piece in pieces:
        body = context.body_of(piece) if piece is not None else None
        if body is None:
            continue
        source, label = maker_of(piece), body.Label
        try:
            stays = any(o not in piece_parts(body) for o in body.Group)
            if not stays and source is not None:
                others = [context.body_of(taker) for taker in _takers_of(source) if taker is not piece]
                joints.go_with_pieces(joints.standing_on(body), body, None, others or [context.body_of(source)])
            stays = stays or bool(delete.plan_bodies([body]).breaks)
            if not stays:
                delete.delete_bodies([body], transaction=False)
        except Exception as exc:
            log("%s, whose piece is gone, was not deleted: %s" % (label, exc))
            stays = _alive(body)
        if stays:
            watcher, _watcher[:] = list(_watcher), []
            try:
                piece.touch()
                doc.recompute()
            finally:
                _watcher[:] = watcher
            continue
        gone.append(label)
        _tell("%s is gone: %s has no piece for it any more" % (label, getattr(source, "Label", "its source")))
    return gone


def _tell(text):
    log(text)
    if App.GuiUp:
        from hybriddesign.gui import status
        status.show("HybridDesign: " + text, 12000)


_before = {}
_step = {}

_rolled = {}
UNDO_SHOWS = {}


def _count(feature):
    try:
        return feature.Shape.countElement("Solid")
    except Exception:
        return 0


def note_pieces(doc):
    forget_pieces(doc.Name)
    for obj in doc.findObjects(FEATURE_TYPE):
        origin = maker_of(obj)
        if origin is not None and (doc.Name, origin.Name) not in _before:
            pieces, everyone, _has, rest = _shares(origin)
            _before[doc.Name, origin.Name] = [App.Vector(t.KeepPoint) for t in everyone], [pieces[i] for i in rest]
    _step[doc.Name] = (_rolled.get(doc.Name, set()) | {body.Name for body in doc.findObjects(context.BODY_TYPE)
                                                       if _count(body.Tip) == 1}, set(), set())


def forget_pieces(doc_name):
    _going.pop(doc_name, None)
    _step.pop(doc_name, None)
    for key in [k for k in _before if k[0] == doc_name]:
        del _before[key]


def _fallen(doc):
    from hybriddesign.ops import patterns
    whole, made, computed = _step.get(doc.Name, ((), (), ()))
    rolled = _rolled.setdefault(doc.Name, set())
    for name in sorted(computed.intersection(whole)) if computed else ():
        body = doc.getObject(name)
        tip = getattr(body, "Tip", None)
        if tip is None or tip.Name in made or _count(tip) < 2 or "Invalid" in tip.State or "Touched" in tip.State:
            continue
        rows = [o for o in body.Group if o.isDerivedFrom("PartDesign::Feature")]
        if not rows or tip is not rows[-1]:
            rolled.add(name)
            continue
        rolled.discard(name)
        keeps = [o for o in rows if is_keep_solid(o)]
        copied = rows[0].TypeId == "PartDesign::FeatureBase" or patterns.is_copy_body(body)
        if not any(getattr(o, "Suppressed", False) for o in keeps) and not (copied and _count(rows[0]) > 1 and not keeps):
            yield body


def built_on(body):
    from hybriddesign.ops import delete, face_follow
    shown = links_showing(body, documents_showing(body))
    places = delete.PATH_PROPERTIES - {"Group"}

    def takes(user):
        for prop in user.PropertiesList:
            if prop not in places and "Link" in user.getTypeIdOfProperty(prop):
                for obj, subs in delete._pairs(getattr(user, prop, None)):
                    if any((obj if "." not in str(sub) else face_follow._leaf(obj, sub)) is body for sub in subs or [""]):
                        return True
        return False
    return [user for user in delete.outside_users([body])
            if not hasattr(user, "JointType") and not hasattr(user, "ObjectToGround") and context.body_of(user) is not body
            and all(user is not link for link in shown) and takes(user)]


def _part(body):
    users = set((context.body_of(user) or user).Label for user in built_on(body))
    if users:
        said = "%s is in %d pieces now and stays one body: %s is built on it" % (
            body.Label, _count(body.Tip), ", ".join(sorted(users)[:3]))
        _tell(said) if body.Visibility else log(said)
        return []
    made = separate_solids(body).bodies
    if made:
        _tell("%s falls into %d pieces now: %s" % (body.Label, len(made) + 1, ", ".join(b.Label for b in made)))
    return made


def settle_new(doc):
    out = []
    _let_go(doc)
    for (doc_name, name), (points, loose) in list(_before.items()):
        feature = doc.getObject(name) if doc_name == doc.Name else None
        if feature is None or "Invalid" in feature.State or "Touched" in feature.State:
            continue
        if len(solids_of(feature.Shape)) <= len(points) + len(loose):
            continue
        pieces, _everyone, _has, free = _shares(feature, loose)
        known = assign(pieces, points + [inner_point(s) for s in loose])
        fresh = [i for i in free if i not in known]
        if fresh:
            made = _give_bodies(feature, [pieces[i] for i in fresh])
            _before[doc_name, name] = points + [inner_point(pieces[i]) for i in fresh], loose
            _tell("%s falls into %d pieces now: %s" % (feature.Label, len(pieces), ", ".join(b.Label for b in made)))
            out += made
    for body in list(_fallen(doc)):
        try:
            out += _part(body)
        except Exception as exc:
            log("%s is in pieces and stays one body: %s" % (body.Label, exc))
    return out


PIECE_SOURCE_KIND = "HDPieceSource"


def is_piece_source(obj):
    return obj is not None and getattr(obj, "HDKind", "") == PIECE_SOURCE_KIND


def piece_parts(body):
    if not context.is_body(body):
        return None, None
    group = list(body.Group)
    for feature in group:
        if not is_keep_solid(feature):
            continue
        base = getattr(feature, "BaseFeature", None)
        if base is None or base.TypeId != "PartDesign::FeatureBase" or all(base is not g for g in group):
            continue
        if getattr(feature, "Piece", False) or is_piece_source(getattr(base, "BaseFeature", None)):
            return base, feature
    return None, None


def is_piece_body(body):
    return piece_parts(body)[1] is not None


def _taken_from(taker):
    return taker.Source if taker.Source is not None else taker.BaseFeature


def _followers(feature):
    found = {}
    for clone in feature.InList:
        if clone.TypeId == "PartDesign::FeatureBase" and clone.BaseFeature is feature:
            found.update((k.ID, k) for k in clone.InList
                         if is_keep_solid(k) and getattr(k, "Piece", False) and not k.Whole and _taken_from(k) is clone)
    return [found[i] for i in sorted(found)]


def maker_of(obj):
    if obj is None:
        return None
    if obj.TypeId == "PartDesign::FeatureBase":
        made = obj.BaseFeature if any(is_keep_solid(k) and getattr(k, "Piece", False) for k in obj.InList) else None
    elif is_keep_solid(obj) and not obj.Whole:
        made = _taken_from(obj)
        if getattr(obj, "Piece", False):
            made = made.BaseFeature if made is not None and made.TypeId == "PartDesign::FeatureBase" else None
    else:
        return None
    return made if made is not None and made.isDerivedFrom("PartDesign::Feature") else None


def _takers_of(feature):
    followers = _followers(feature)
    if followers:
        return takers(followers[0])
    return [k for k in feature.InList if is_keep_solid(k) and not k.Whole and _taken_from(k) is feature][:1]


def takers(taker):
    source = _taken_from(taker)
    if getattr(taker, "Piece", False):
        origin = source.BaseFeature if source is not None and source.TypeId == "PartDesign::FeatureBase" else None
    else:
        origin = source
        while origin is not None and not _followers(origin):
            origin = None if is_keep_solid(origin) else getattr(origin, "BaseFeature", None)
    body = context.body_of(origin) if origin is not None else None
    if body is None:
        return [taker]
    rows = list(body.Group)
    own = next((o for o in rows[rows.index(origin) + 1:] if is_keep_solid(o) and not o.Whole), None) \
        if origin in rows else None
    out = ([own] if own is not None else []) + _followers(origin)
    return out if taker in out else [taker]


def is_live_piece(body):
    clone, piece = piece_parts(body)
    return piece is not None and bool(getattr(piece, "Piece", False)) and not is_piece_source(clone.BaseFeature)


def piece_bodies_of(obj):
    features = list(obj.Group) if context.is_body(obj) else [obj]
    out = []
    for feature in features:
        for user in getattr(feature, "InList", []):
            if user.TypeId != "PartDesign::FeatureBase" or user.BaseFeature is not feature:
                continue
            owner = context.body_of(user)
            if owner is None or owner is obj or any(owner is b for b in out):
                continue
            clone, _piece = piece_parts(owner)
            if clone is user and is_live_piece(owner):
                out.append(owner)
    return out


def detach_piece(body):
    clone, piece = piece_parts(body)
    if piece is None or not is_live_piece(body):
        return None
    doc = body.Document
    source = doc.addObject("Part::Feature", "PieceSource")
    source.addProperty("App::PropertyString", "HDKind", "Pieces", "Marks the static shape of a detached piece body")
    source.HDKind = PIECE_SOURCE_KIND
    source.setEditorMode("HDKind", 1)
    source.Shape = unlocated(piece.Shape)
    source.Label = "%s (source)" % body.Label
    parent = context.component_of(body)
    if parent is not None:
        try:
            parent.addObject(source)
        except Exception as exc:
            log("the source of %s stays at the document root: %s" % (body.Label, exc))
    _set_visible(source, False)
    clone.BaseFeature = source
    piece.Piece = False
    log("detached %s: it keeps %.6f mm3 as a plain body" % (body.Label, piece.Shape.Volume))
    return source


CLONE_TYPE = "PartDesign::FeatureBase"


def _alive(obj):
    try:
        return obj is not None and obj.isAttachedToDocument()
    except Exception:
        return False


def leftover_of(obj):
    try:
        if is_keep_solid(obj):
            base = getattr(obj, "BaseFeature", None)
            source = getattr(base, "BaseFeature", None) if base is not None and base.TypeId == CLONE_TYPE else None
            if not (getattr(obj, "Piece", False) or is_piece_source(source)):
                return None, None
            for body in (getattr(obj, "_Body", None), context.body_of(obj), context.body_of(base) if base else None):
                if context.is_body(body):
                    return body, source if is_piece_source(source) else None
            return None, None
        if obj.TypeId != CLONE_TYPE:
            return None, None
        source = getattr(obj, "BaseFeature", None)
        source = source if is_piece_source(source) else None
        owner = getattr(obj, "_Body", None)
        owner = owner if context.is_body(owner) else context.body_of(obj)
        bodies = [owner] if context.is_body(owner) else [b for b in obj.Document.Objects if context.is_body(b)]
        for wanted in ("on it", "on nothing"):
            for body in bodies:
                for feature in body.Group:
                    if feature is obj or not is_keep_solid(feature):
                        continue
                    base = getattr(feature, "BaseFeature", None)
                    if (base is obj if wanted == "on it" else base is None) and \
                            (getattr(feature, "Piece", False) or source is not None):
                        return body, source
    except Exception as exc:
        log("piece watcher could not read %s: %s" % (getattr(obj, "Name", obj), exc))
    return None, None


def leftover_pending(feature):
    return any(watcher.holds(feature) for watcher in _watcher)


def delete_leftover(body, gone="", sources=()):
    from hybriddesign.ops import delete
    doc = body.Document
    label = body.Label
    sources = [s for s in sources if _alive(s)]
    extra = []
    for feature in body.Group:
        if feature.TypeId == CLONE_TYPE and is_piece_source(getattr(feature, "BaseFeature", None)):
            if all(feature.BaseFeature is not s for s in sources):
                sources.append(feature.BaseFeature)
        elif feature.isDerivedFrom("PartDesign::Feature") and not is_keep_solid(feature) \
                and feature.TypeId != CLONE_TYPE:
            extra.append(feature.Label)
    kept_clone = any(f.TypeId == CLONE_TYPE for f in body.Group)
    delete._remove_body(body)
    for source in sources:
        if _alive(source) and not [u for u in source.InList if not delete.is_holder(u)]:
            doc.removeObject(source.Name)
    why = ("without %s it would show the whole cut again" % (gone or "its piece") if kept_clone else
           "without %s its piece has nothing to stand on" % (gone or "its clone"))
    message = "Deleted %s as a whole: it is a leftover piece of a cut, and %s%s. Undo brings it back" % (
        label, why, " (%s went with it)" % ", ".join(extra) if extra else "")
    App.Console.PrintWarning("[HD] %s\n" % message)
    if App.GuiUp:
        try:
            from hybriddesign.gui import status
            status.show("HybridDesign: " + message, 12000)
        except Exception:
            pass
    return message


class PieceWatcher(object):
    HD_COPY_SLOTS = {"slotCreatedObject": main_thread.COPY_SKIP, "slotRecomputedObject": main_thread.COPY_SKIP}

    def __init__(self):
        self._leftovers = []
        self._busy = False

    def slotDeletedObject(self, obj):
        if self._busy:
            return
        try:
            doc = obj.Document
            if doc is None or getattr(doc, "Transacting", False) or not doc.HasPendingTransaction:
                return
            if not obj.isDerivedFrom("PartDesign::Feature"):
                return
            for body in piece_bodies_of(obj):
                detach_piece(body)
            body, source = leftover_of(obj)
            if body is None:
                return
            for _doc, known, _label, sources in self._leftovers:
                if known is body:
                    if source is not None:
                        sources.append(source)
                    return
            self._leftovers.append((doc.Name, body, obj.Label, [source] if source is not None else []))
        except Exception as exc:
            log("piece watcher: %s" % exc)

    def slotCreatedObject(self, obj):
        step = _step.get(getattr(obj.Document, "Name", None))
        if step:
            step[1].add(obj.Name)

    def slotRecomputedObject(self, obj):
        step = _step.get(getattr(obj.Document, "Name", None))
        if step and obj.TypeId == context.BODY_TYPE:
            step[2].add(obj.Name)

    def holds(self, feature):
        if not self._leftovers:
            return False
        body = getattr(feature, "_Body", None)
        body = body if context.is_body(body) else context.body_of(feature)
        return body is not None and any(known is body for _doc, known, _label, _sources in self._leftovers)

    def slotOpenTransaction(self, doc, _name):
        try:
            if not self._busy and not getattr(doc, "Transacting", False) and not doc.Temporary and not doc.Partial:
                note_pieces(doc)
        except Exception as exc:
            log("piece watcher: the pieces of %s were not counted: %s" % (getattr(doc, "Name", doc), exc))

    def _settle_new(self):
        for doc_name in sorted(set(name for name, _feature in _before) | set(_going) | set(_step)):
            try:
                doc = App.listDocuments().get(doc_name)
                if doc is not None and doc.HasPendingTransaction and not getattr(doc, "Transacting", False):
                    settle_new(doc)
            except Exception as exc:
                log("piece watcher: a new piece in %s got no body: %s" % (doc_name, exc))
            _step.pop(doc_name, None)

    def slotBeforeCloseTransaction(self, abort):
        leftovers, self._leftovers = self._leftovers, []
        if abort or self._busy:
            return
        self._busy = True
        try:
            self._settle_new()
            for doc_name, body, label, sources in leftovers:
                try:
                    doc = App.getDocument(doc_name)
                    if getattr(doc, "Transacting", False) or not doc.HasPendingTransaction:
                        continue

                    if not _alive(body) or is_piece_body(body):
                        continue
                    delete_leftover(body, label, sources)
                except Exception as exc:
                    log("piece watcher could not delete the rest of %s: %s" % (getattr(body, "Name", body), exc))
        finally:
            self._busy = False

    def slotAbortTransaction(self, doc):
        self._forget(doc)

    def slotUndoDocument(self, doc):
        for keep, name in [(k[1], name) for k, name in UNDO_SHOWS.items() if k[0] == doc.Name]:
            feature = doc.getObject(name) if doc.getObject(keep) is None else None
            if feature is not None and getattr(context.body_of(feature), "Tip", None) is feature:
                _set_visible(feature, True)

    def slotDeletedDocument(self, doc):
        self._forget(doc)
        name = getattr(doc, "Name", "")
        _rolled.pop(name, None)
        for key in [k for k in UNDO_SHOWS if k[0] == name]:
            del UNDO_SHOWS[key]

    def _forget(self, doc):
        try:
            name = doc.Name
        except Exception:
            del self._leftovers[:]
            return
        forget_pieces(name)
        self._leftovers[:] = [entry for entry in self._leftovers if entry[0] != name]


_watcher = []


def install_watcher():
    if not _watcher:
        watcher = PieceWatcher()
        main_thread.add_app_observer(watcher)
        _watcher.append(watcher)
    return _watcher[0]


def uninstall_watcher():
    while _watcher:
        try:
            main_thread.remove_app_observer(_watcher.pop())
        except Exception:
            pass
