# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Healing an imported solid exactly, so every body operation works on it as target and as tool."""
import FreeCAD as App
import Part

from hybriddesign import log
from hybriddesign.ops import pcurve_repair


TRAP_SURFACES = ("Cylinder", "Cone", "Sphere", "Toroid", "SurfaceOfRevolution")


def refine_trap_faces(shape):
    out = []
    for i, face in enumerate(getattr(shape, "Faces", None) or []):
        try:
            kind = type(face.Surface).__name__
        except Exception:
            continue
        if kind not in TRAP_SURFACES:
            continue
        if any(over > pcurve_repair.MAX_OVERSHOOT for _d, over in pcurve_repair.overshoots(face)):
            out.append(i)
    return out


def local(shape):
    copy = shape.copy()
    copy.Placement = App.Placement()
    return copy


def needs_healing(shape):
    if shape is None or shape.isNull():
        return False
    try:
        if pcurve_repair.wide_faces(shape):
            return True
        if any(s.Volume < 0 for s in shape.Solids):
            return True
        inside = [sh for so in shape.Solids for sh in so.Shells]
        return any(sh.isClosed() and not any(sh.isSame(i) for i in inside) for sh in shape.Shells)
    except Exception as exc:
        log("healing check raised: %s" % exc)
        return False


def open_problem(shape, label):
    from hybriddesign.ops import external
    if external.solidify(shape):
        return ""
    if shape.Faces:
        edges = external.open_edges(shape)
        if edges:
            return "%s is a surface, not a solid: %d open edge%s" % (label, len(edges), "" if len(edges) == 1 else "s")
        return "%s is a set of faces that do not close into a solid" % label
    if shape.Edges:
        return "%s holds only curves, no solid" % label
    return "%s holds no solid" % label


def sew(shape):
    faces = shape.Faces
    if not faces:
        return None, 0.0, False
    tolerance = max(float(shape.getTolerance(1)), 1e-7)
    sewn = Part.makeCompound([face.copy() for face in faces])
    try:
        sewn.sewShape(tolerance)
    except Exception as exc:
        log("sewing raised: %s" % exc)
        return None, tolerance, False
    shells = sewn.Shells
    closed = bool(shells) and len(sewn.Faces) == len(faces) and all(sh.isClosed() for sh in shells) \
        and sum(len(sh.Faces) for sh in shells) == len(faces)
    return sewn, tolerance, closed


def heal_solids(shape, label="the part"):
    from hybriddesign.ops import external
    problem = open_problem(shape, label)
    notes = []
    if problem and shape.Faces and not shape.Solids:
        sewn, tolerance, closed = sew(shape)
        if closed:
            shape = sewn
            problem = open_problem(shape, label)
            if not problem:
                notes.append("%d loose faces sewn into a closed solid at %.3g mm, the file's own tolerance"
                             % (len(shape.Faces), tolerance))
        elif sewn is not None and len(shape.Faces) > 1:
            edges = external.open_edges(sewn)
            if edges and len(edges) < len(external.open_edges(shape)):
                problem = "%s is a surface, not a solid: %d open edge%s after sewing its %d faces" % (
                    label, len(edges), "" if len(edges) == 1 else "s", len(shape.Faces))
    if problem:
        return [], [], problem
    solids = external.solidify(shape)
    made = len(solids) - len(shape.Solids)
    if made > 0:
        notes.append("%d closed shell%s made solid" % (made, "" if made == 1 else "s"))
    out = []
    for solid in solids:
        if solid.Volume < 0:
            solid = solid.copy()
            solid.reverse()
            notes.append("a solid turned inside out was turned right side out")
        try:
            valid = solid.isValid()
        except Exception:
            valid = False
        if not valid:
            fixed = solid.copy()
            try:
                fixed.fix(1e-7, 1e-7, 1e-3)
                if fixed.isValid():
                    solid = fixed
                    notes.append("an invalid solid was made valid by ShapeFix")
            except Exception as exc:
                log("ShapeFix on %s raised: %s" % (label, exc))
        if pcurve_repair.wide_faces(solid):
            try:
                repaired, what = pcurve_repair.repair(solid)
                solid = repaired
                notes.append("%s repaired" % what)
            except pcurve_repair.RepairError as exc:
                notes.append("faces wider than their period could not be repaired exactly (%s)" % exc.message)
        out.append(solid)
    return out, notes, ""


def heal_object(obj):
    if obj is None or obj.TypeId != "Part::Feature":
        return []
    shape = obj.Shape
    if shape.isNull() or not needs_healing(shape):
        return []
    solids, notes, problem = heal_solids(local(shape), obj.Label)
    if problem or not solids or not notes:
        return []
    new = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
    new.Placement = App.Placement(obj.Placement)
    obj.Shape = new
    log("%s healed in place: %s" % (obj.Label, "; ".join(notes)))
    return notes
