# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Imported STEP / IGES / BREP parts become native, exact HybridDesign bodies."""
import collections
import os

import FreeCAD as App
import Part

from hybriddesign import log, main_thread
from hybriddesign.ops import context, dedup, external, heal

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "ImportAsBodies"


def enabled():
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))


QUALITY_ANGLE_KEY = "ImportAngularDeflection"
QUALITY_DEVIATION_KEY = "ImportDeviation"
QUALITY_USE_FREECAD_KEY = "ImportUseFreeCADMesh"
QUALITY_ANGLE = 15.0
QUALITY_DEVIATION = 0.5


def display_quality_settings():
    grp = App.ParamGet(PARAM)
    angle = grp.GetFloat(QUALITY_ANGLE_KEY, QUALITY_ANGLE)
    deviation = grp.GetFloat(QUALITY_DEVIATION_KEY, QUALITY_DEVIATION)
    use_freecad = grp.GetBool(QUALITY_USE_FREECAD_KEY, False) or angle <= 0 or deviation <= 0
    return (float(angle) if angle > 0 else QUALITY_ANGLE, float(deviation) if deviation > 0 else QUALITY_DEVIATION,
            bool(use_freecad))


def set_display_quality(angle, deviation, use_freecad=False):
    grp = App.ParamGet(PARAM)
    grp.SetFloat(QUALITY_ANGLE_KEY, float(angle))
    grp.SetFloat(QUALITY_DEVIATION_KEY, float(deviation))
    grp.SetBool(QUALITY_USE_FREECAD_KEY, bool(use_freecad))


def display_quality():
    angle, deviation, use_freecad = display_quality_settings()
    if use_freecad:
        return None
    return angle, deviation


class Report(object):
    def __init__(self):
        self.bodies = []
        self.components = []
        self.healed = []
        self.bases = []
        self.refine_off = []
        self.skipped = []
        self.imported = None
        self.candidates = None
        self.linked = []
        self.dedup_engine = None
        self.dedup_seconds = 0.0

    def changed(self):
        return bool(self.bodies or self.components or self.healed or self.bases or self.refine_off or self.linked)

    def lines(self, source=None):
        name = os.path.basename(source) if source else "Convert Imports to Bodies"
        out = []
        if self.bodies:
            out.append(("message", "%s: %d bod%s made (%s)%s" % (
                name, len(self.bodies), "y" if len(self.bodies) == 1 else "ies", ", ".join(self.bodies),
                ("; new component%s %s" % ("" if len(self.components) == 1 else "s", ", ".join(self.components)))
                if self.components else "")))
        for label, notes in self.healed:
            out.append(("message", "%s healed exactly: %s" % (label, "; ".join(notes))))
        for label, bodies, notes in self.bases:
            out.append(("message", "%s, the base of %s, healed exactly: %s" % (label, ", ".join(bodies), "; ".join(notes))))
        if self.refine_off:
            out.append(("message", "Refine turned off on %s: refining merged imported faces into one wider than a "
                                   "full turn, which FreeCAD's kernel cuts wrong" % ", ".join(self.refine_off)))
        if self.linked:
            targets = sorted(set(body for _label, body in self.linked))
            out.append(("message", "%s: %d part%s repeat%s a design already imported (%s) and became link%s to its "
                                   "body - one shape, one mesh, one place in the file; Make Independent turns a copy "
                                   "back into its own body" % (
                                       name, len(self.linked), "" if len(self.linked) == 1 else "s",
                                       "s" if len(self.linked) == 1 else "",
                                       ", ".join(targets[:6]) + (" and %d more" % (len(targets) - 6)
                                                                 if len(targets) > 6 else ""),
                                       "" if len(self.linked) == 1 else "s")))
        for label, why in self.skipped:
            out.append(("warning", "%s was left as it was imported: %s" % (label, why)))
        if not out:
            if self.imported == 0:
                out.append(("message", "%s: FreeCAD's importer brought nothing into the document, so there is "
                                       "nothing to turn into bodies" % name))
            elif self.imported and not self.candidates:
                out.append(("message", "%s: nothing to turn into bodies - the import holds no part with a shape"
                            % name))
            else:
                out.append(("message", "%s: nothing to turn into bodies - every imported part already is one" % name))
        return out


def announce(report, source=None):
    for kind, text in report.lines(source):
        (App.Console.PrintWarning if kind == "warning" else App.Console.PrintMessage)("[HD] %s\n" % text)


def _alive(obj):
    try:
        return obj.isAttachedToDocument()
    except Exception:
        return False


def _users(obj):
    out = []
    for user in obj.InList:
        if context.is_container(user) or user.TypeId in ("App::DocumentObjectGroup", "PartDesign::FeatureBase"):
            continue
        if context.is_body(user) and getattr(user, "BaseFeature", None) is obj:
            continue
        out.append(user)
    return out


def _into_root(root, part):
    world = part.getGlobalPlacement()
    root.addObject(part)
    part.Placement = root.getGlobalPlacement().inverse().multiply(world)


def _copy_appearance(source, targets):
    if not App.GuiUp:
        return
    try:
        view = source.ViewObject
        appearance = getattr(view, "ShapeAppearance", None)
        if appearance is None:
            return
        for target in targets:
            tv = getattr(target, "ViewObject", None)
            if tv is not None and hasattr(tv, "ShapeAppearance"):
                tv.ShapeAppearance = appearance
    except Exception as exc:
        log("the colours of %s were not carried over: %s" % (getattr(source, "Label", "?"), exc))


def _convert_feature(doc, root_of, feat, report, tuck, was_visible):
    label = feat.Label
    built = external.bodies_built_on(feat)
    if built:
        notes = heal.heal_object(feat)
        for body in built:
            report.refine_off.extend(external.untrap_refine(body))
        if notes:
            report.bases.append((label, [b.Label for b in built], notes))

            external.home_source(feat, built)
        return []
    users = _users(feat)
    if users:
        report.skipped.append((label, "%s uses it" % ", ".join(u.Label for u in users)))
        return []
    shape = feat.Shape
    if shape.isNull() or not shape.Faces:
        report.skipped.append((label, "it has no faces"))
        return []
    solids, notes, problem = heal.heal_solids(heal.local(shape), label)
    if problem:
        report.skipped.append((label, problem))
        return []
    mark = None
    old_shape, old_parent = shape.copy(), context.parent_container(feat)
    container = old_parent
    made = []
    try:
        if container is None:
            root = root_of()
            container = mark = root.newObject(context.PART_TYPE, "Component")
            container.Label = "%s component" % label
            container.Placement = root.getGlobalPlacement().inverse()
            container.addObject(feat)
        placement = App.Placement(feat.Placement)
        pieces = [feat]
        if notes or len(solids) > 1 or shape.ShapeType != "Solid":
            first = solids[0].copy()
            first.Placement = placement
            feat.Shape = first
        for index, solid in enumerate(solids[1:], 2):
            extra = doc.addObject("Part::Feature", "Part__Feature")
            mark = mark or extra
            extra.Visibility = feat.Visibility
            piece = solid.copy()
            piece.Placement = placement
            extra.Shape = piece
            extra.Label = "%s %d" % (label, index)
            container.addObject(extra)
            _copy_appearance(feat, [extra])
            pieces.append(extra)
        for piece in pieces:
            body = external.to_body(piece, doc, separate=False, many=True)
            mark = mark or body
            tuck(body)
            _copy_appearance(piece, [body] + [o for o in body.Group if o.TypeId == "PartDesign::FeatureBase"])
            if not was_visible:
                body.Visibility = False
            made.append(body)
        if container is not old_parent:
            for body in made:
                body.Label = context.next_label(doc, "Body")
            container.Label = label
    except Exception as exc:
        mark = mark or next(iter(external.bodies_built_on(feat)), None)
        for name in reversed(external.made_since(doc, mark)):
            try:
                if doc.getObject(name) is not None and name != feat.Name:
                    doc.removeObject(name)
            except Exception:
                pass
        try:
            if old_parent is not None and context.parent_container(feat) is not old_parent:
                old_parent.addObject(feat)
            feat.Shape = old_shape
            feat.Label = label
            feat.Visibility = was_visible
        except Exception:
            pass
        report.skipped.append((label, "it could not be turned into a body: %s" % exc))
        return []
    if notes:
        report.healed.append((label, notes))
    report.bodies.extend(b.Label for b in made)
    if container is not old_parent:
        report.components.append(container.Label)
    return made


def _paint(materials):
    return [tuple(m.DiffuseColor[:3]) + (m.Transparency,) for m in materials]


def _same_faces(twin, mine, body, theirs, matrix):
    amount = collections.Counter(mine)
    if amount != collections.Counter(theirs):
        return False
    common = max(amount, key=lambda paint: (amount[paint], paint))
    here, there = dedup.world_of(twin), dedup.world_of(body)
    if len(here.Faces) != len(mine) or len(there.Faces) != len(theirs):
        return False
    near = 1e-5 * max(1.0, here.BoundBox.DiagonalLength)
    left = [(paint, matrix.multVec(face.CenterOfMass), face.Area)
            for paint, face in zip(theirs, there.Faces) if paint != common]
    for paint, face in zip(mine, here.Faces):
        if paint == common:
            continue
        centre, area = face.CenterOfMass, face.Area
        for index, (other, place, size) in enumerate(left):
            if other == paint and (place - centre).Length <= near and abs(size - area) <= near * near + 1e-5 * area:
                del left[index]
                break
        else:
            return False
    return True


def _own_colours(twin, body, matrix, alike):
    if not App.GuiUp:
        return None
    try:
        materials = twin.ViewObject.ShapeAppearance
        mine, theirs = _paint(materials), _paint(body.ViewObject.ShapeAppearance)
        if len(set(mine)) == 1 or len(set(theirs)) == 1:
            same = set(mine) == set(theirs)
        else:
            same = mine == theirs if alike else _same_faces(twin, mine, body, theirs, matrix)
        return None if same else materials
    except Exception as exc:
        log("the colours of %s were not read: %s" % (twin.Label, exc))
        return None


class _Copies(object):
    def __init__(self, doc):
        self.doc = doc
        self.waiting = {}

    def add(self, twin, link, container, inside, label, shown, body):
        self.waiting.setdefault(container.Name, []).append((twin, link, container, inside, label, shown, body))

    def place(self, report):
        failed = []
        for entries in self.waiting.values():
            container = entries[0][2]
            try:
                links = dict((e[0].Name, e[1]) for e in entries if e[3])
                if links:
                    order = list(container.Group)

                    container.Group = [o for o in order if o.Name not in links]
                    container.Group = [links.get(o.Name, o) for o in order]
                rest = [e[1] for e in entries if not e[3]]
                if rest:
                    container.addObjects(rest)
            except Exception as exc:
                log("the copies in %s were not linked: %s" % (container.Label, exc))
                for twin, link, _container, inside, _label, _shown, _body in entries:
                    self.doc.removeObject(link.Name)
                    if inside and context.parent_container(twin) is not container:
                        container.addObject(twin)
                    failed.append(twin)
                continue
            for twin, link, _container, _inside, label, shown, body in entries:
                self.doc.removeObject(twin.Name)
                link.Label = label
                link.Visibility = shown
                report.linked.append((label, body.Label))
        self.waiting = {}
        return failed


def _link_twin(doc, root_of, twin, matrix, body, copies, shown, alike, whole):
    label = twin.Label
    own = _own_colours(twin, body, matrix, alike)
    if own is not None and len(set(_paint(own))) > 1:
        return False
    parent = context.parent_container(twin)
    container = parent if parent is not None else root_of()
    try:
        link = dedup.link_twin(doc, twin, matrix, body, container, whole and alike)
    except Exception as exc:
        log("%s was not linked to %s: %s" % (label, body.Label, exc))
        return False
    if own is not None:
        try:
            name = "ShapeAppearance" if "ShapeAppearance" in link.ViewObject.PropertiesList else "ShapeMaterial"
            setattr(link.ViewObject, name, (own[0],) if name == "ShapeAppearance" else own[0])
            link.ViewObject.OverrideMaterial = True
        except Exception as exc:
            log("the colour of %s was not carried over: %s" % (label, exc))
    copies.add(twin, link, container, parent is not None, label, shown, body)
    return True


class unseen(object):
    def __init__(self):
        self.shown, self.new, self.mine, self.on = {}, set(), False, False

    def __enter__(self):
        if App.GuiUp:
            main_thread.add_app_observer(self)
            self.on = True
        return self.shown

    def __exit__(self, kind, *exc):
        if self.on:
            main_thread.remove_app_observer(self)
        if kind is not None:
            show_rest(self.shown)
        return False

    def slotCreatedObject(self, obj):
        if obj.TypeId == "Part::Feature":
            self.new.add((obj.Document.Name, obj.Name))

    def slotBeforeChangeObject(self, obj, prop):
        if self.mine or not self.new:
            return
        key = obj.Document.Name, obj.Name
        if key not in self.new or obj.ViewObject is None:
            return
        self.new.discard(key)
        self.mine = True
        try:
            obj.Visibility = False
            self.shown[key] = True
        finally:
            self.mine = False

    def slotChangedObject(self, obj, prop):
        if prop == "Visibility" and not self.mine and (obj.Document.Name, obj.Name) in self.shown:
            self.shown[(obj.Document.Name, obj.Name)] = bool(obj.Visibility)


def show_rest(shown):
    count = 0
    for (doc_name, name), seen in list(shown.items()):
        if not seen:
            continue
        try:
            obj = App.getDocument(doc_name).getObject(name)
            if obj is not None and not obj.Visibility and not external.bodies_built_on(obj):
                obj.Visibility = True
                count += 1
        except Exception as exc:
            log("%s stays hidden: %s" % (name, exc))
    shown.clear()
    return count


feature_listeners = []


converting = False


def _tell_feature(index, total, feat):
    for listener in list(feature_listeners):
        try:
            listener(index, total, feat)
        except Exception as exc:
            log("import progress listener failed: %s" % exc)


def convert(doc, objects, report=None, shown=None):
    report = report or Report()
    alive = [o for o in objects if _alive(o)]
    features = [o for o in alive if o.TypeId == "Part::Feature" and context.body_of(o) is None]
    report.candidates = len(features)
    if not features:
        return report

    roots = []

    def root_of():
        if not roots:
            roots.append(context.ensure_root(doc, adopt=False))
        return roots[0]

    top_parts = [o for o in alive if o.TypeId == context.PART_TYPE and context.parent_container(o) is None]

    twins_of, proto_of, solids = dedup.plan([f for f in features if not external.bodies_built_on(f) and not _users(f)],
                                            report)
    made_by, holders, copies = {}, {}, _Copies(doc)

    def seen(feat):
        return (shown or {}).get((doc.Name, feat.Name), bool(feat.Visibility))

    def tuck(body):
        holder = context.parent_container(body)
        if holder is not None and holder.Name not in holders:
            holders[holder.Name] = holder
            external.tuck_sources(holder)
    global converting
    converting = True
    try:
        for index, feat in enumerate(features, 1):
            _tell_feature(index, len(features), feat)
            name = feat.Name
            if name in proto_of:
                continue
            made = _convert_feature(doc, root_of, feat, report, tuck, seen(feat))
            if name in twins_of:
                made_by[name] = made
        for name, twins in twins_of.items():
            made = made_by.get(name) or []
            body = made[0] if len(made) == 1 else None
            whole = body is not None and any(alike for _twin, _matrix, alike in twins) and dedup.stands_as(body, solids[name])
            for twin, matrix, alike in twins:
                if not _alive(twin):
                    continue
                if body is None or not _link_twin(doc, root_of, twin, matrix, body, copies, seen(twin), alike, whole):
                    _convert_feature(doc, root_of, twin, report, tuck, seen(twin))
        for twin in copies.place(report):
            _convert_feature(doc, root_of, twin, report, tuck, seen(twin))
        for holder in holders.values():
            if _alive(holder):
                external.tuck_sources(holder)
    finally:
        converting = False
    for body in set(b for made in made_by.values() for b in made):
        dedup.label_usage(body)
    for part in top_parts:
        if _alive(part) and part is not context.find_root(doc) and context.parent_container(part) is None \
                and any(context.is_body(o) for o in part.OutListRecursive):
            _into_root(root_of(), part)
    if show_rest(shown or {}) or report.changed():
        doc.recompute()
    return report


def document_candidates(doc):
    out = []
    for obj in doc.Objects:
        if obj.TypeId != "Part::Feature" or context.body_of(obj) is not None:
            continue
        try:
            if obj.Shape.isNull() or not obj.Shape.Faces:
                continue
        except Exception:
            continue
        out.append(obj)
    return out


def convert_document(doc):
    return convert(doc, document_candidates(doc))
