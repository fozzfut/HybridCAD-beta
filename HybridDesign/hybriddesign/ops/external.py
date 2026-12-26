# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Geometry that comes from outside HybridDesign: imported STEP/IGES shapes and what is built on them."""
import re

import FreeCAD as App
import Part

from hybriddesign import HDError, log
from hybriddesign.ops import context, geometry, mesh_box, refusal

KIND = "HDFacetedCopy"
DEFLECTION = 0.05
ANGULAR = 0.5236
REL_TOL = 1e-5
ABS_TOL = 1e-3


NOISE = 0.005


class KernelFailure(HDError):
    def __init__(self, message, hint="", tools=()):
        super().__init__(message, hint)
        self.tools = list(tools)


def kinked_edges(shape):
    out = []
    for edge in getattr(shape, "Edges", []):
        try:
            curve = edge.Curve
        except Exception:
            continue
        if not isinstance(curve, Part.BSplineCurve):
            continue
        first, last = edge.ParameterRange
        knots, mults = curve.getKnots(), curve.getMultiplicities()
        if any(m >= curve.Degree and first + 1e-9 < k < last - 1e-9 for k, m in zip(knots, mults)):
            out.append(edge)
    return out


def defects(shape):
    from hybriddesign.ops import heal, pcurve_repair
    parts = []
    try:
        wide = pcurve_repair.wide_faces(shape)
        if wide and not pcurve_repair.kernel_mishandles_wide_periodic_faces():
            wide = []
        trap = heal.refine_trap_faces(shape)
        worst = max([o for i in wide + trap for _d, o in pcurve_repair.overshoots(shape.Faces[i])] or [0.0])
    except Exception:
        wide, trap, worst = [], [], 0.0
    if wide or trap:
        count = len(wide) + len(trap)
        parts.append("%d face%s up to %.2g rad wider than a full turn%s" % (
            count, "" if count == 1 else "s", worst,
            (" (%d of them more than an exact repair may move)" % len(trap)) if trap else ""))
    try:
        if not shape.isValid():
            parts.append("an invalid shape")
        elif shape.Solids and shape.Volume < 0:
            parts.append("its faces turned inside out (negative volume)")
    except Exception:
        pass
    return " and ".join(parts)


def origin(body):
    base = getattr(body, "BaseFeature", None)
    if base is not None and base.TypeId.startswith("PartDesign::"):
        base = getattr(base, "BaseFeature", None)
    return base


def describe(body):
    source = origin(body)
    if source is not None:
        return "%s (built on %s)" % (body.Label, source.Label)
    return body.Label


def trusted_volume(shape):
    try:
        import MeshPart
        volume = shape.Volume
        deflection = max(shape.BoundBox.DiagonalLength * 1e-3, 1e-3)
        mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=deflection, AngularDeflection=ANGULAR,
                                      Relative=False)
        if not mesh.isSolid():
            return None
        meshed = abs(mesh.Volume)
        return volume if abs(abs(volume) - meshed) <= 0.02 * meshed else None
    except Exception as exc:
        log("volume check raised: %s" % exc)
        return None


def _contains(outer, inner, tol):
    return (outer.XMin <= inner.XMin + tol and outer.YMin <= inner.YMin + tol and outer.ZMin <= inner.ZMin + tol
            and outer.XMax >= inner.XMax - tol and outer.YMax >= inner.YMax - tol and outer.ZMax >= inner.ZMax - tol)


def disagreement(base, tool):
    try:
        if not base.Solids or not tool.Solids:
            return None
        cut = base.cut(tool)
        common = base.common(tool)
        fuse = base.fuse(tool)
    except Exception as exc:
        log("kernel check raised: %s" % exc)
        return float("inf")
    vb, vt = trusted_volume(base), trusted_volume(tool)
    scale = min(abs(v) for v in (vb, vt, base.Volume, tool.Volume) if v is not None)
    floor = max(ABS_TOL, REL_TOL * (abs(base.Volume) + abs(tool.Volume)), NOISE * scale)
    errors = []
    if vb is not None:
        errors.append(abs(cut.Volume + common.Volume - vb))
        if vt is not None:
            errors.append(abs(vb + vt - common.Volume - fuse.Volume))
    tol = max(ABS_TOL, base.getTolerance(1), tool.getTolerance(1))

    try:
        outer = mesh_box.outer_box(fuse)
        if not (_contains(outer, base.BoundBox, tol) and _contains(outer, tool.BoundBox, tol)):
            errors.append(abs(vt if vt is not None else tool.Volume))
    except Exception:
        pass
    error = max(errors) if errors else 0.0
    return error if error > floor else None


def faceted(shape, deflection=DEFLECTION):
    import MeshPart
    pieces = []
    for solid in shape.Solids or []:
        mesh = MeshPart.meshFromShape(Shape=solid, LinearDeflection=float(deflection),
                                      AngularDeflection=ANGULAR, Relative=False)
        faces = Part.Shape()
        faces.makeShapeFromMesh(mesh.Topology, 1e-3)

        shells = faces.Shells

        shell = shells[0] if len(shells) == 1 and len(shells[0].Faces) == len(faces.Faces) else None

        if not mesh.isSolid() or shell is None or not shell.isClosed():
            raise HDError("FreeCAD's mesher leaves gaps in the surface of this shape (%d facets, not closed)"
                          % mesh.CountFacets)
        piece = Part.Solid(shell)
        if piece.Volume < 0:
            piece.reverse()
        if abs(piece.Volume - abs(solid.Volume)) > 0.02 * abs(solid.Volume):
            raise HDError("The faceted copy holds %.3f mm3 where the shape holds %.3f mm3"
                          % (piece.Volume, abs(solid.Volume)))
        pieces.append(piece)
    if not pieces:
        raise HDError("There is no solid to facet")
    return pieces[0] if len(pieces) == 1 else Part.makeCompound(pieces)


class FacetedCopy(object):
    def __init__(self, obj, source=None, deflection=DEFLECTION):
        self.ensure_properties(obj)
        obj.Proxy = self
        if source is not None:
            obj.Source = source
        obj.Deflection = float(deflection)

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Source" not in have:
            obj.addProperty("App::PropertyLink", "Source", "Faceted", "The object this is a faceted copy of")
        if "Deflection" not in have:
            obj.addProperty("App::PropertyFloat", "Deflection", "Faceted",
                            "Largest distance of a facet from the source surface, mm")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Faceted", "Marks a HybridDesign faceted copy")
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    @refusal.one_line()
    def execute(self, obj):
        source = obj.Source
        if source is None or source.Shape.isNull() or not source.Shape.Solids:
            raise refusal.Refused("there is no solid to copy")
        obj.Shape = faceted(source.Shape, max(obj.Deflection, 1e-3))

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_faceted_copy(obj):
    return getattr(obj, "HDKind", "") == KIND


IMPORTED_KIND = "HDImportedShape"
SKIP_TYPES = ("App::Origin", "App::Line", "App::Plane", "App::Point", "App::DocumentObjectGroup",
              "Sketcher::SketchObject", "Spreadsheet::Sheet")


def shape_of(obj):
    try:
        shape = Part.getShape(obj, "", needSubElement=False, transform=True)
    except Exception:
        return None
    return None if shape is None or shape.isNull() else shape


def world_shape(obj):
    shape = shape_of(obj)
    if shape is None:
        return None
    parent = context.parent_container(obj)
    if parent is not None:
        shape = shape.copy()
        try:
            shape.Placement = geometry.global_placement(parent).multiply(shape.Placement)
        except Exception:
            shape.Placement = parent.Placement.multiply(shape.Placement)
    return shape


def open_edges(shape):
    uses = {}
    for face in shape.Faces:
        for edge in face.Edges:
            if getattr(edge, "Degenerated", False):
                continue
            uses.setdefault(edge.hashCode(), [edge, set()])[1].add(face.hashCode())
    return [edge for edge, faces in uses.values() if len(faces) == 1 and not _seam_of_one_face(edge, shape)]


def _seam_of_one_face(edge, shape):
    count = 0
    for face in shape.Faces:
        count += sum(1 for e in face.Edges if e.isSame(edge))
    return count >= 2


def _free_closed_shells(shape):
    made = []
    inside = [sh for so in shape.Solids for sh in so.Shells]
    for shell in shape.Shells:
        if any(shell.isSame(s) for s in inside):
            continue
        if shell.isClosed():
            solid = Part.Solid(shell)
            if solid.Volume < 0:
                solid.reverse()
            made.append(solid)
    return made


def solidify(shape):
    return [s.copy() for s in shape.Solids] + _free_closed_shells(shape)


def solidified_count(shape):
    return len(shape.Solids) + len(_free_closed_shells(shape))


def solid_problem(obj):
    shape = shape_of(obj)
    label = getattr(obj, "Label", "?")
    if shape is None:
        return "%s has no shape" % label
    if solidified_count(shape):
        return ""
    if shape.Faces:
        edges = open_edges(shape)
        if edges:
            return "%s is a surface, not a solid: %d open edge%s" % (label, len(edges), "" if len(edges) == 1 else "s")
        return "%s is a set of faces that do not close into a solid" % label
    if shape.Edges:
        return "%s holds only curves, no solid" % label
    return "%s holds no solid" % label


class ImportedShape(object):
    def __init__(self, obj, source=None, own_frame=False):
        self.ensure_properties(obj)
        obj.Proxy = self
        if own_frame:
            obj.addProperty("App::PropertyBool", "OwnFrame", "Imported", "The solid is in the source's own frame")
            obj.OwnFrame = True
            obj.setEditorMode("OwnFrame", 1)
        if source is not None:
            obj.Source = source

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Source" not in have:
            obj.addProperty("App::PropertyXLink", "Source", "Imported", "The object this solid is read from")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Imported", "Marks a HybridDesign imported shape")
        if obj.HDKind != IMPORTED_KIND:
            obj.HDKind = IMPORTED_KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    @refusal.one_line()
    def execute(self, obj):
        source = obj.Source
        if source is None:
            raise refusal.Refused("the source is gone")
        problem = solid_problem(source)
        if problem:
            raise refusal.Refused(problem)
        pieces = solidify(shape_of(source))
        result = pieces[0].copy() if len(pieces) == 1 else Part.makeCompound(pieces)
        if getattr(obj, "OwnFrame", False):
            from hybriddesign.ops import placed
            placement = App.Placement(source.Placement).inverse().multiply(result.Placement)
            result.Placement = App.Placement() if placed.is_identity(placement, 1e-12) else placement

        placement = result.Placement
        if not placement.isIdentity():
            result.Placement = App.Placement()
            result.transformShape(placement.toMatrix(), True)

        from hybriddesign.ops import heal
        if heal.needs_healing(result):
            healed, _notes, problem = heal.heal_solids(result, source.Label)
            if healed and not problem:
                result = healed[0] if len(healed) == 1 else Part.makeCompound(healed)
        obj.Shape = result

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_imported_shape(obj):
    return getattr(obj, "HDKind", "") == IMPORTED_KIND


DATUM_BASES = ("Part::Datum", "App::Plane", "App::Line", "App::Point", "App::LocalCoordinateSystem")


def is_datum(obj):
    for base in DATUM_BASES:
        try:
            if obj.isDerivedFrom(base):
                return True
        except Exception:
            return False
    return False


def convertible(obj):
    if obj is None or context.is_body(obj) or context.body_of(obj) is not None:
        return False
    if obj.TypeId in SKIP_TYPES or is_datum(obj) or context.is_container(obj):
        return False
    if context.linked_body(obj) is not None:
        return False
    shape = shape_of(obj)
    return shape is not None and bool(shape.Faces)


def body_source(obj):
    base = getattr(obj, "BaseFeature", None) if context.is_body(obj) else None
    if base is None:
        return None
    return base.Source if is_imported_shape(base) else base


def _needs_intermediate(obj, doc, shape):
    if obj.Document is not doc or not obj.isDerivedFrom("Part::Feature"):
        return True
    if obj.TypeId.startswith("PartDesign::"):
        return True
    return solidified_count(shape) != len(shape.Solids)


def to_bodies(obj, doc=None):
    pieces = []
    body = to_body(obj, doc, separate=True, pieces=pieces)
    return [body] + pieces


def base_placement_kept(body):
    return any(o.isDerivedFrom("PartDesign::FeatureBase") and "UseLegacyBaseFeaturePlacement" in o.PropertiesList
               for o in (getattr(body, "Group", None) or []))


def to_body(obj, doc=None, separate=True, pieces=None, many=False):
    existing = bodies_built_on(obj)
    if len(existing) == 1:
        return existing[0]
    if existing:
        raise HDError("%s is the base of %d bodies (%s)" % (obj.Label, len(existing), ", ".join(b.Label for b in existing)),
                      "Pick the body to use instead of %s" % obj.Label)
    doc = doc or obj.Document
    if obj.Document is not doc and (not obj.Document.FileName or not doc.FileName):
        unsaved = [d.Label for d in (obj.Document, doc) if not d.FileName]
        raise HDError("%s lives in another document, and %s %s not saved yet"
                      % (obj.Label, " and ".join(unsaved), "is" if len(unsaved) == 1 else "are"),
                      "Save both documents, then repeat the command - or copy %s into this document" % obj.Label)
    problem = solid_problem(obj)
    if problem:
        raise HDError(problem, "Close the surface in the CAD it came from, or make a solid of it "
                               "(Part > Create a copy > Refine / Shape builder) and use that")
    shape = shape_of(obj)
    parent = context.parent_container(obj)

    container = parent if (obj.Document is doc and context.is_container(parent)) else context.ensure_root(doc)
    frame = geometry.global_placement(parent) if parent is not None else App.Placement()
    label = obj.Label
    first = None
    from hybriddesign.ops import component, joints
    held = obj.Document is doc and bool(component.joints_of(obj))
    gone = []
    try:
        placement = geometry.global_placement(container).inverse().multiply(frame).multiply(obj.Placement)
        if held or _needs_intermediate(obj, doc, shape):
            base = first = doc.addObject("Part::FeaturePython", "Imported")
            ImportedShape(base, obj, own_frame=True)
            base.Label = "Solid of %s" % label
            if obj.Document is doc and parent is not None:
                parent.addObject(base)
        else:
            base = obj
        if base is not obj:
            try:
                base.Visibility = False
            except Exception:
                pass
        body = container.newObject(context.BODY_TYPE, "Body")
        first = first or body
        body.BaseFeature = base
        if base is obj and base_placement_kept(body):
            placement = geometry.global_placement(container).inverse().multiply(frame)
        body.Placement = placement
        if obj.Document is doc:
            obj.Label = "%s (source)" % label
        body.Label = label
        if many:
            for step in ([base] if base is not obj else []) + list(body.Group) + [body]:
                step.recompute()
        else:
            doc.recompute()
        count = len(body.Shape.Solids) if not body.Shape.isNull() else 0
        if not count or "Invalid" in body.State:
            why = base.getStatusString() if "Invalid" in getattr(base, "State", []) else "no solid"
            raise HDError("%s could not be turned into a body: %s" % (label, why))

        try:
            obj.Visibility = False
        except Exception:
            pass
        if held:
            gone = joints.hand_over(obj, body)
            doc.recompute()
        if separate and count > 1:
            from hybriddesign.ops import solids
            made = solids.separate_solids(body, inside=True)
            if pieces is not None:
                pieces.extend(made.bodies)
    except Exception:
        joints.come_back(gone)
        for name in reversed(made_since(doc, first)):
            try:
                doc.removeObject(name)
            except Exception:
                pass
        if obj.Document is doc:
            obj.Label = label
            try:
                obj.Visibility = True
            except Exception:
                pass
        doc.recompute()
        raise
    if many:
        return body
    if obj.Document is doc and context.parent_container(obj) is container:
        tuck_sources(container)
    log("%s turned into a body (%s, %d solid(s), %.6f mm3)" % (label, "via %s" % base.Label if base is not obj else "BaseFeature",
                                                             count, body.Shape.Volume))
    return body


def made_since(doc, first):
    return [] if first is None else [o.Name for o in doc.Objects if o.ID >= first.ID]


def bodies_built_on(obj):
    out = []
    if obj is None:
        return out
    try:
        users = list(obj.InList)
    except Exception:
        return out
    for user in users:
        if context.is_body(user) and getattr(user, "BaseFeature", None) is obj:
            found = [user]
        elif is_imported_shape(user) and getattr(user, "Source", None) is obj:
            found = [b for b in user.InList if context.is_body(b) and getattr(b, "BaseFeature", None) is user]
        else:
            found = []
        for body in found:
            if all(body is not b for b in out):
                out.append(body)
    return out


_TRAP_SEEN = {}


def _trapped(heal, feature):
    shape = feature.Shape
    try:
        key = (feature.Document.Name, feature.Name, shape.hashCode(), shape.countElement("Face"))
    except Exception:
        return heal.refine_trap_faces(shape)
    if key not in _TRAP_SEEN:
        if len(_TRAP_SEEN) > 20000:
            _TRAP_SEEN.clear()
        _TRAP_SEEN[key] = heal.refine_trap_faces(shape)
    return _TRAP_SEEN[key]


def untrap_refine(body):
    from hybriddesign.ops import heal
    off = []
    tip = getattr(body, "Tip", None)
    try:
        if tip is not None and getattr(tip, "Refine", None) is not None and not _trapped(heal, tip) \
                and not getattr(tip, "Shape", None).isNull():
            return []
    except Exception as exc:
        log("refine check of %s raised: %s" % (getattr(tip, "Label", "?"), exc))
    for feature in list(getattr(body, "Group", []) or []):
        try:
            if getattr(feature, "Refine", False) and _trapped(heal, feature):
                feature.Refine = False
                off.append(feature)
        except Exception as exc:
            log("refine check of %s raised: %s" % (feature.Label, exc))
    if not off:
        return []
    body.Document.recompute()
    back = [f for f in off if heal.refine_trap_faces(f.Shape)]
    for feature in back:
        feature.Refine = True
    if back:
        body.Document.recompute()
    return [f.Label for f in off if all(f is not b for b in back)]


SOURCES_LABEL = "Sources"


def _plain_group_of(obj):
    return next((u for u in obj.InList if u.TypeId == "App::DocumentObjectGroup" and obj in (u.Group or [])), None)


def untucked_sources(container):
    out = []
    for o in list(getattr(container, "Group", []) or []):
        if o.TypeId == "App::DocumentObjectGroup" or o.isDerivedFrom("PartDesign::Feature") \
                or not (o.isDerivedFrom("Part::Feature") or o.TypeId in context.LINK_TYPES):
            continue
        used = any(getattr(u, "BaseFeature", None) is o for u in o.InList) \
            or not o.Visibility and any(body_source(body) is o for body in bodies_built_on(o))
        if used and _plain_group_of(o) is None:
            out.append(o)
    return out


def tuck_sources(container):
    loose = untucked_sources(container) if container is not None else []
    if not loose:
        return 0

    folder = next((o for o in container.Group if o.TypeId == "App::DocumentObjectGroup"
                   and re.fullmatch(SOURCES_LABEL + r"\d*", o.Label)), None)
    if folder is None:
        folder = container.newObject("App::DocumentObjectGroup", "Sources")
        folder.Label = SOURCES_LABEL
    for o in loose:
        folder.addObject(o)
    return len(loose)


def tuck_document_sources(doc):
    holders = [o for o in doc.Objects if o.TypeId in (context.PART_TYPE, "Assembly::AssemblyObject")]
    todo = [h for h in holders if untucked_sources(h)]
    if not todo:
        return 0
    doc.openTransaction("HD Group Sources")
    try:
        moved = sum(tuck_sources(h) for h in todo)
    except Exception:
        doc.abortTransaction()
        raise
    doc.commitTransaction()
    App.Console.PrintMessage("[HD] %s: %d hidden source shape(s) of %s put into their 'Sources' folder (Undo takes "
                             "it back)\n" % (doc.Label, moved, ", ".join(h.Label for h in todo[:6])))
    return moved


def home_source(source, bodies):
    direct = [b for b in bodies or [] if getattr(b, "BaseFeature", None) is source]
    if source is None or not direct or not source.isDerivedFrom("App::GeoFeature"):
        return False
    home = context.parent_container(direct[0])
    if home is None or any(context.parent_container(b) is not home for b in direct):
        return False
    if source.getParentGeoFeatureGroup() is home:
        return False
    world = geometry.global_placement(source)
    home.addObject(source)
    source.Placement = geometry.global_placement(home).inverse().multiply(world)
    log("%s moved into %s, where %s is built on it" % (source.Label, home.Label, ", ".join(b.Label for b in direct)))
    return True


def exact_base(body):
    from hybriddesign.ops import heal
    if body is None or not context.is_body(body):
        return []
    base = getattr(body, "BaseFeature", None)
    notes = []
    if base is not None and base.TypeId == "Part::Feature":
        if heal.needs_healing(base.Shape):
            from hybriddesign.ops import progress
            progress.report("Healing %s exactly: faces a hair wider than a full turn (no facets)" % base.Label)
        done = heal.heal_object(base)
        if done:
            notes.append("%s, the imported base of %s, healed exactly: %s" % (base.Label, body.Label, "; ".join(done)))
            home_source(base, bodies_built_on(base))
    elif base is not None and is_imported_shape(base) and heal.needs_healing(base.Shape):
        base.touch()
        notes.append("%s read again and healed exactly" % base.Label)
    if notes:
        body.Document.recompute()
    off = untrap_refine(body)
    if off:
        notes.append("Refine turned off on %s: refining merged imported faces into one wider than a full turn, "
                     "which FreeCAD's kernel cuts wrong" % ", ".join(off))
    for note in notes:
        App.Console.PrintMessage("[HD] %s\n" % note)
    return notes


def _next_to(body, copy):
    parent = context.component_of(body)
    if parent is not None:
        before = list(parent.Group)
        parent.addObject(copy)
        for pulled in [o for o in parent.Group if o is not copy and all(o is not b for b in before)]:
            try:
                parent.removeObject(pulled)
            except Exception as exc:
                log("could not give %s back: %s" % (pulled.Label, exc))
    copy.Source = body
    try:
        copy.Visibility = False
    except Exception:
        pass


def faceted_copy(body, deflection=DEFLECTION):
    doc = body.Document
    for user in body.InList:
        if is_faceted_copy(user) and user.Source is body and abs(user.Deflection - deflection) < 1e-9:
            return user
    copy = doc.addObject("Part::FeaturePython", "Faceted")
    FacetedCopy(copy, None, deflection)
    copy.Label = "Faceted %s" % body.Label
    _next_to(body, copy)
    doc.recompute([copy])
    if copy.Shape.isNull() or not copy.Shape.Solids or "Invalid" in copy.State:
        why = copy.getStatusString() if "Invalid" in copy.State else ""
        doc.removeObject(copy.Name)
        raise HDError("A faceted copy of %s cannot be built either%s" % (body.Label, (": %s" % why) if why else ""),
                      "%s is too damaged for FreeCAD: export it again from the CAD it came from" % body.Label)
    log("faceted copy %s: %d facets, %.6f mm3 (source %.6f mm3)"
        % (copy.Label, len(copy.Shape.Faces), copy.Shape.Volume, body.Shape.Volume))
    return copy


REPAIRED_KIND = "HDRepairedCopy"


class RepairedCopy(object):
    def __init__(self, obj, source=None):
        self.ensure_properties(obj)
        obj.Proxy = self
        if source is not None:
            obj.Source = source

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Source" not in have:
            obj.addProperty("App::PropertyLink", "Source", "Repaired", "The object this is an exactly repaired copy of")
        if "Repair" not in have:
            obj.addProperty("App::PropertyString", "Repair", "Repaired", "What the last recompute repaired")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Repaired", "Marks a HybridDesign repaired copy")
        if obj.HDKind != REPAIRED_KIND:
            obj.HDKind = REPAIRED_KIND
        for prop in ("HDKind", "Repair"):
            if "ReadOnly" not in obj.getEditorMode(prop):
                obj.setEditorMode(prop, 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    @refusal.one_line()
    def execute(self, obj):
        from hybriddesign.ops import pcurve_repair
        source = obj.Source
        if source is None or source.Shape.isNull() or not source.Shape.Solids:
            raise refusal.Refused("there is no solid to copy")
        shape = source.Shape.copy()

        placement = shape.Placement
        if not placement.isIdentity():
            shape.Placement = App.Placement()
            shape.transformShape(placement.toMatrix(), True)
        fixed, what = pcurve_repair.repair(shape)
        obj.Repair = what or "nothing to repair"
        obj.Shape = fixed if fixed is not None else shape

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_repaired_copy(obj):
    return getattr(obj, "HDKind", "") == REPAIRED_KIND


def repaired_copy(body):
    from hybriddesign.ops import pcurve_repair
    doc = body.Document
    for user in body.InList:
        if is_repaired_copy(user) and user.Source is body:
            return user
    if not pcurve_repair.wide_faces(body.Shape):
        raise pcurve_repair.RepairError("%s has no face this repair can fix" % body.Label)
    copy = doc.addObject("Part::FeaturePython", "Repaired")
    RepairedCopy(copy, None)
    copy.Label = "Repaired %s" % body.Label
    _next_to(body, copy)
    doc.recompute([copy])
    if copy.Shape.isNull() or not copy.Shape.Solids or "Invalid" in copy.State:
        why = copy.getStatusString() if "Invalid" in copy.State else ""
        doc.removeObject(copy.Name)
        raise pcurve_repair.RepairError("%s cannot be repaired exactly%s" % (body.Label, (": %s" % why) if why else ""))
    log("repaired copy %s: %s, %.6f mm3 (source %.6f mm3)"
        % (copy.Label, copy.Repair, copy.Shape.Volume, body.Shape.Volume))
    return copy
