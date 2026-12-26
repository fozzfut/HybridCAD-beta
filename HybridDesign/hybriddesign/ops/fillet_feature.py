# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A fillet whose edges each carry their own radius: one feature, one kernel operation."""
import math
import re
import sys

import FreeCAD as App
import Part
from hybriddesign import log, main_thread

from hybriddesign.ops import edge_id, element_names, geometry, new_base

FEATURE_TYPE = "PartDesign::FeaturePython"
KIND = "HDFillet"


CHAMFER_KIND = "HDChamfer"
SCRATCH = "HDFilletScratch"
ERR = "Err"
GENERIC_KERNEL_STATUS = "command not done"
INVALID_SOLID = "the kernel built a solid that is not valid"


TOLERANCE_GAP = "the kernel left gaps between the faces of the fillet"
GAP_LIMIT = 0.01
GAP_GROWTH = 10.0

MISFIT = "the fillet's ball does not fit a curved face of its edge"


DIAGNOSE_LIMIT = 48


NAMED_LIMIT = 8


class FilletRefused(ValueError):
    pass


def is_hd_fillet(obj):
    try:
        return (obj is not None and obj.TypeId == FEATURE_TYPE
                and getattr(obj, "HDKind", "") == KIND)
    except Exception:
        return False


def is_hd_chamfer(obj):
    try:
        return (obj is not None and obj.TypeId == FEATURE_TYPE
                and getattr(obj, "HDKind", "") == CHAMFER_KIND)
    except Exception:
        return False


def is_hd_blend(obj):
    return is_hd_fillet(obj) or is_hd_chamfer(obj)


def noun(chamfer):
    return ("chamfer", "size", "s") if chamfer else ("fillet", "radius", "r")


def edge_index(name):
    text = str(name)
    if not text.startswith("Edge"):
        raise ValueError("%s is not an edge name" % text)
    index = int(text[4:])
    if index < 1:
        raise ValueError("%s is not an edge name" % text)
    return index


LOST = "?"


def pairs(obj):
    return [(row.name, row.radius, row.common) for row in rows(obj)]


def _radii_of(obj, count):
    common = float(obj.Radius.Value)
    own = list(obj.EdgeRadii)
    out = []
    for position in range(count):
        value = own[position] if position < len(own) else 0.0
        out.append((float(value), False) if value > 0 else (common, True))
    return out


class Row(object):
    __slots__ = ("stored", "current", "radius", "common", "why", "signature", "kept", "maker")

    def __init__(self, stored, current, radius, common, why, signature=None, kept="", maker=""):
        self.stored, self.current = stored, current
        self.radius, self.common = float(radius), bool(common)
        self.why, self.signature, self.kept, self.maker = why, signature, kept, maker

    @property
    def broken(self):
        return self.current is None

    @property
    def name(self):
        return self.current or LOST + self.stored

    def __repr__(self):
        return "Row(%r -> %r, r=%g, %s)" % (self.stored, self.current, self.radius, self.why)


def _links_of(obj):
    try:
        links = obj.EdgeLinks
    except Exception:
        return []
    base = obj.BaseFeature
    for owner, subs in links:
        if owner is base:
            return [str(name) for name in subs]
    return []


def _sigs_of(obj):
    try:
        return [edge_id.decode(text) for text in obj.EdgeSigs]
    except Exception:
        return []


def _ids_of(obj):
    return [str(name) for name in getattr(obj, "EdgeIds", None) or []]


def _makers_of(obj):
    return [str(maker) for maker in getattr(obj, "EdgeMakers", None) or []]


def _lost_link(obj, row, name):
    return LOST + name + ("_gone" if gone_with(obj, row) else "")


def _maker(base, name):
    made = ""
    try:
        for obj, called, before in edge_id.traced(base, name, "Edge"):
            made = str(obj.ID)
            if _born(called, before):
                break
        return made
    except Exception as exc:
        log("%s of %s: what made it was not read (%s)" % (name, base.Label, exc))
        return ""


def _makers_here(obj, found):
    from hybriddesign.ops import context
    body, doc = context.body_of(obj), obj.Document
    makers = {row.maker for row in found if row.maker and not row.broken}
    return all(made is not None and context.body_of(made) is body for made in (doc.getObject(int(m)) for m in makers))


def _born(name, before):
    steps = re.findall(r";:([GMU])\d*[;#]", name[len(before):] if before and name.startswith(before) else name)
    return bool(steps) and steps[-1] == "G"


def gone_with(obj, row):
    if not row.broken or not row.maker:
        return None
    made = obj.Document.getObject(int(row.maker))
    if made is None:
        return "an operation that was deleted", False
    return (made.Label, True) if getattr(made, "Suppressed", False) else None


def bare(objects):
    return [o for o in objects if (is_hd_fillet(o) or is_hd_chamfer(o)) and not list(o.EdgeNames)]


def bare_note(objects):
    return ", ".join("%s has no edge left to %s" % (o.Label, "chamfer" if is_hd_chamfer(o) else "round") for o in objects)


def rows(obj, shape=None, known=None):
    base = obj.BaseFeature
    if shape is None:
        shape = None if base is None else base.Shape
    names = [str(name) for name in obj.EdgeNames]
    radii = _radii_of(obj, len(names))
    links, sigs, ids, makers = _links_of(obj), _sigs_of(obj), _ids_of(obj), _makers_of(obj)
    out = []
    mapped = shape is not None and not shape.isNull() and edge_id.has_element_map(shape)
    if known is None:
        known = None if shape is None or shape.isNull() else edge_id.index(shape)
    for position, name in enumerate(names):
        radius, common = radii[position]
        sig = sigs[position] if position < len(sigs) else None
        link = links[position] if position < len(links) else ""
        kept = ids[position] if position < len(ids) else ""
        if shape is None or shape.isNull():
            out.append(Row(name, None, radius, common, "the base has no shape", sig, kept))
            continue
        if sig is None and not link:
            current = name if _has_edge(shape, name) else None
            out.append(Row(name, current, radius, common,
                           "the stored name" if current else "the base has no %s" % name, sig, kept))
            continue
        index = edge_id.by_name(shape, link, kept)
        if index is not None:
            out.append(Row(name, "Edge%d" % index, radius, common, "its name", sig, kept))
            continue
        index = edge_id.resolve(shape, sig, known) if sig is not None else None
        if index is not None:
            out.append(Row(name, "Edge%d" % index, radius, common, "geometry", sig, kept))
            continue
        current, why = edge_id.resolve_row(shape, link, None, mapped)
        if current is None and sig is not None:
            index = edge_id.resolve_stretched(shape, sig, known)
            if index is not None:
                current, why = "Edge%d" % index, edge_id.STRETCHED
        out.append(Row(name, current, radius, common, why, sig, kept))
    for row, maker in zip(out, makers):
        row.maker = maker
    return out


def settle(obj, found):
    shape = obj.BaseFeature.Shape
    away = [gone_with(obj, row) for row in found]
    if any(row.broken and gone is None for row, gone in zip(found, away)):
        return
    stay = [n for n, gone in enumerate(away) if gone is None or gone[1]]
    if len(stay) < len(found):
        own = list(obj.EdgeRadii)
        obj.EdgeRadii = [own[n] for n in stay if n < len(own)]
        found = [found[n] for n in stay]
    lost = dict((n, row) for n, row in enumerate(found) if row.broken)
    names = [row.current or row.stored for row in found]
    links = [_lost_link(obj, lost[n], name) if n in lost else name for n, name in enumerate(names)]
    items = dict((item[0], item) for item in edge_id.index(shape))
    if (_links_of(obj) != links or [str(name) for name in obj.EdgeNames] != names or len(_makers_of(obj)) != len(names)
            or not _makers_here(obj, found)
            or _ids_of(obj) != [row.kept if row.broken else edge_id.lasting_name(shape, row.current) for row in found]
            or any(edge_index(row.current) not in items
                   or not edge_id.same_edge(items[edge_index(row.current)], row.signature) for row in found if not row.broken)):
        obj.EdgeNames = names
        adopt_refs(obj, shape, lost)


def naming(obj, found):
    return "HDC" if is_hd_chamfer(obj) else "HDF", {"edges": [edge_index(row.current) for row in found if not row.broken]}


def _has_edge(shape, name):
    try:
        return getattr(shape.getElement(str(name)), "ShapeType", "") == "Edge"
    except Exception:
        return False


def adopt_refs(obj, shape=None, lost=None):
    lost = lost or {}
    base = obj.BaseFeature
    if shape is None:
        shape = None if base is None else base.Shape
    names = [str(name) for name in obj.EdgeNames]
    if shape is None or shape.isNull():
        return False
    sigs = []
    reader = edge_id.Reader(shape)
    for position, name in enumerate(names):
        sig = lost[position].signature if position in lost else reader.of_name(name)
        sigs.append(edge_id.encode(sig))
    ids = [lost[position].kept if position in lost else edge_id.lasting_name(shape, name)
           for position, name in enumerate(names)]
    makers = [lost[position].maker if position in lost else _maker(base, name) if base is not None else ""
              for position, name in enumerate(names)]
    names = [_lost_link(obj, lost[position], name) if position in lost else name for position, name in enumerate(names)]
    try:
        if list(obj.EdgeSigs) != sigs:
            obj.EdgeSigs = sigs
        if _ids_of(obj) != ids:
            obj.EdgeIds = ids
        if _makers_of(obj) != makers and hasattr(obj, "EdgeMakers"):
            obj.EdgeMakers = makers
        links = [(base, tuple(names))] if base is not None and names else []
        if _links_of(obj) != names:
            obj.EdgeLinks = links
    except Exception as exc:
        App.Console.PrintLog("[HD] fillet references not stored: %s\n" % exc)
        return False
    return True


def edit_rows(obj, add=(), drop=None):
    own = list(obj.EdgeRadii)
    kept = [(row, own[position] if position < len(own) else 0.0)
            for position, row in enumerate(rows(obj)) if position != drop]
    names = [row.current or row.stored for row, _value in kept] + [str(name) for name in add]
    radii = [value if value > 0 else 0.0 for _row, value in kept] + [0.0] * len(add)
    if [str(name) for name in obj.EdgeNames] != names:
        obj.EdgeNames = names
    if own != radii:
        obj.EdgeRadii = radii
    return adopt_refs(obj, lost=dict((position, row) for position, (row, _value) in enumerate(kept) if row.broken))


def take_names(obj, swaps, links=None):
    links = _links_of(obj) if links is None else links
    names, base = [str(name) for name in obj.EdgeNames], obj.BaseFeature
    if len(links) != len(names) or base is None or base.Shape.isNull():
        return False
    radii, sigs, ids, makers = list(obj.EdgeRadii), list(obj.EdgeSigs), _ids_of(obj), _makers_of(obj)
    reader = edge_id.Reader(base.Shape)
    out = []
    for position, (link, name) in enumerate(zip(links, names)):
        radius = radii[position] if position < len(radii) else 0.0
        maker = makers[position] if position < len(makers) else ""
        if not swaps.get(link):
            out.append((name, LOST + link.lstrip(LOST) if link in swaps else link, radius,
                        sigs[position] if position < len(sigs) else "", ids[position] if position < len(ids) else "", maker))
            continue
        out.extend((new, new, radius, edge_id.encode(reader.of_name(new)), edge_id.lasting_name(base.Shape, new), maker)
                   for new in swaps[link] if all(new != row[1] for row in out))
    obj.EdgeNames = [row[0] for row in out]
    obj.EdgeRadii = [row[2] for row in out]
    obj.EdgeSigs = [row[3] for row in out]
    obj.EdgeIds = [row[4] for row in out]
    if hasattr(obj, "EdgeMakers"):
        obj.EdgeMakers = [row[5] for row in out]
    obj.EdgeLinks = [(base, tuple(row[1] for row in out))]
    return True


def picks(obj):
    return [(name, getattr(obj, name)) for name in ("EdgeNames", "EdgeRadii", "EdgeSigs", "EdgeIds", "EdgeMakers", "EdgeLinks")
            if name in obj.PropertiesList]


def put_back(obj, state):
    for name, value in state:
        setattr(obj, name, value)


def error(obj):
    try:
        if "Invalid" in obj.State or "Error" in obj.State:
            return obj.getStatusString()
    except Exception:
        pass
    return ""


def _mm(value):
    return "%g" % round(float(value), 6)


def _named(items, limit=NAMED_LIMIT, letter="r"):
    text = ", ".join("Edge%d (%s=%s mm)" % (index, letter, _mm(radius)) for index, radius in items[:limit])
    if len(items) > limit:
        text += " and %d more" % (len(items) - limit)
    return text


def _plumbing(frame):
    code = frame.f_code
    name = code.co_filename.replace("\\", "/")
    return (name.startswith("<frozen ") or "/encodings/" in name or "shibokensupport" in name
            or code.co_name in ("feature_import", "feature_imported") or _stdlib(name))


def _stdlib_dir():
    import os
    try:
        return os.path.normcase(os.path.dirname(os.path.abspath(os.__file__))).replace("\\", "/") + "/"
    except Exception:
        return None


_STDLIB = [None, False]


def _stdlib(name):
    if not _STDLIB[1]:
        _STDLIB[0], _STDLIB[1] = _stdlib_dir(), True
    base = _STDLIB[0]
    if not base:
        return False
    import os
    path = os.path.normcase(name).replace("\\", "/")
    return path.startswith(base) and "/site-packages/" not in path


class _Quiet(object):
    def __init__(self):
        self.muted = []
        self.hooked = False
        self.armed = False

    def hold(self):
        if self.muted:
            return
        self._hook()
        names = []
        try:
            for name in App.Console.GetObservers():
                if App.Console.GetStatus(name, ERR):
                    App.Console.SetStatus(name, ERR, False)
                    names.append(name)
        except Exception:
            self.muted = names
            self.release()
            return
        self.muted = names
        if App.GuiUp:
            try:
                from PySide import QtCore
                QtCore.QTimer.singleShot(0, self.release)
            except Exception:
                pass
        self._arm()

    def _arm(self):
        if not self.muted or self.armed:
            return
        try:
            if sys.getprofile() is None:
                sys.setprofile(self._first_call)
                self.armed = True
        except Exception:
            self.armed = False

    def _first_call(self, frame, event, arg):
        if event != "call" or _plumbing(frame):
            return
        self.release()

    def _disarm(self):
        if not self.armed:
            return
        self.armed = False
        try:
            if sys.getprofile() == self._first_call:
                sys.setprofile(None)
        except Exception:
            pass

    def release(self, *args):
        self._disarm()
        names, self.muted = self.muted, []
        for name in names:
            try:
                App.Console.SetStatus(name, ERR, True)
            except Exception:
                pass

    def holding(self):
        return bool(self.muted)

    def _hook(self):
        if not self.hooked:
            try:
                main_thread.add_app_observer(self)
                self.hooked = True
            except Exception as exc:
                App.Console.PrintLog("[HD] fillet refusal hook not installed: %s\n" % exc)

    def uninstall(self):
        self.release()
        if self.hooked:
            try:
                main_thread.remove_app_observer(self)
            except Exception:
                pass
            self.hooked = False

    def slotRecomputedObject(self, obj):
        if self.muted:
            self.release()

    def slotRecomputedDocument(self, doc):
        if self.muted:
            self.release()


_QUIET = _Quiet()


def console_muted():
    return _QUIET.holding()


def uninstall():
    _QUIET.uninstall()


class _Scratch:
    def __init__(self, shape, chamfer=False):
        self.base = shape
        self.active = App.ActiveDocument.Name if App.ActiveDocument else None
        self.doc = App.newDocument(SCRATCH, hidden=True, temp=True)
        try:
            self.doc.UndoMode = 0
        except Exception:
            pass
        holder = self.doc.addObject("Part::Feature", "Holder")

        from hybriddesign.ops.scratch import mapless
        plain = mapless(shape, copy_geometry=False)
        holder.Shape = plain if plain is not None else shape
        self.op = self.doc.addObject("Part::Chamfer" if chamfer else "Part::Fillet", "Op")
        self.op.Base = holder

    def run(self, edges, checked=True):
        self.op.Edges = [(index, radius, radius) for index, radius in edges]
        self.op.recompute()
        state = self.op.State
        result = self.op.Shape
        if "Invalid" in state or "Error" in state or result.isNull() or not result.Solids:
            return None, self.op.getStatusString()
        if not result.isValid():
            result = _mended(self.base, result, edges)
            if result is None:
                return None, INVALID_SOLID
        gap = tolerance_gap(self.base, result) if checked else None
        if gap is not None:
            return None, gap_status(gap)
        return result.copy(), ""

    def close(self):
        try:
            App.closeDocument(self.doc.Name)
        finally:
            if self.active and App.ActiveDocument is not None \
                    and App.ActiveDocument.Name != self.active \
                    and self.active in App.listDocuments():
                App.setActiveDocument(self.active)


def _kernel(shape, radius, edges, chamfer=False):
    if chamfer:
        return shape.makeChamfer(float(radius), edges)
    return shape.makeFillet(float(radius), edges)


def _mended(shape, result, edges):
    from hybriddesign.ops import turned_seam
    try:
        mended = result.copy()
        mended.fix(1e-7, 1e-7, 1e-3)
        if (mended.isNull() or not mended.isValid() or len(mended.Solids) != 1 or len(result.Solids) != 1
                or len(mended.Faces) != len(result.Faces) or tolerance_gap(shape, mended) is not None
                or abs(mended.Volume - result.Volume) > 1e-7 * abs(shape.Volume)
                or turned_seam.implausible(shape, mended, edges)):
            return None
    except Exception as exc:
        log("the kernel's result was not mended: %s: %s" % (type(exc).__name__, exc))
        return None
    log("the kernel left a wire of the fillet in a wrong order: put right")
    return mended


def _refused_alone(shape, index, radius, chamfer=False):
    return _kernel_refuses(shape, index, radius, chamfer) and (not chamfer or _flat(shape, [(index, radius)]) is None)


def _kernel_refuses(shape, index, radius, chamfer=False):
    if not chamfer and misfits(shape, [(index, radius)]):
        return True
    try:
        alone = _kernel(shape, radius, [shape.Edges[index - 1]], chamfer)
    except Exception:
        return True
    return (alone.isNull() or not alone.Solids or not alone.isValid()
            or tolerance_gap(shape, alone) is not None)


def _edge_count(shape):
    try:
        return int(shape.countElement("Edge"))
    except Exception:
        return len(shape.Edges)


def _picked_edges(shape, edges, known=None):
    if known:
        by_position = dict((position, edge) for position, edge, _kind, _box, _length, _mid, _ends in known)
        if all(index in by_position for index, _radius in edges):
            return [by_position[index] for index, _radius in edges]
    all_edges = shape.Edges
    return [all_edges[index - 1] for index, _radius in edges]


def _direct(shape, edges, known=None, chamfer=False):
    radii = set(round(float(radius), 12) for _index, radius in edges)
    if len(radii) != 1 or not edges:
        return None
    try:
        count = _edge_count(shape)
        if any(index < 1 or index > count for index, _radius in edges):
            return None
        result = _kernel(shape, edges[0][1], _picked_edges(shape, edges, known), chamfer)
    except Exception:
        return None
    try:
        if result.isNull() or not result.Solids:
            return None
        if not result.isValid():
            return _mended(shape, result, edges)
    except Exception:
        return None
    return result


def try_build(shape, edges, known=None, through=False, checked=True, chamfer=False, as_built=False):
    if chamfer:
        return _try_plain(shape, edges, known, checked, True, as_built)
    if checked and misfits(shape, edges):
        return None, MISFIT
    if through:
        from hybriddesign.ops import fillet_through
        rounded = fillet_through.build(shape, edges, lambda base, rows: _try_plain(base, rows, None, checked, False, as_built))
        if rounded is not None:
            gap = tolerance_gap(shape, rounded) if checked else None
            if gap is not None:
                return None, gap_status(gap)
            return _document_shape(rounded), ""
    return _try_plain(shape, edges, known, checked, False, as_built)


def misfits(shape, edges):
    from hybriddesign.ops import fillet_fit
    try:
        return fillet_fit.misfits(shape, edges)
    except Exception as exc:
        App.Console.PrintLog("[HD] fillet fit not checked: %s\n" % exc)
        return []


def tolerance_gap(base, result):
    try:
        after = float(result.getTolerance(1))
        before = float(base.getTolerance(1))
    except Exception:
        return None
    if after > max(GAP_LIMIT, GAP_GROWTH * before):
        return after
    return None


def gap_status(gap):
    return "%s (up to %s mm)" % (TOLERANCE_GAP, "%.3g" % gap)


def quality_problem(obj, exact=True):
    try:
        base = obj.BaseFeature
        if base is None or base.Shape.isNull() or obj.Shape.isNull():
            return ""
        shape = base.Shape
        count = _edge_count(shape)
        work = []
        if exact:
            for row in rows(obj, shape):
                if not row.broken:
                    work.append((edge_index(row.current), row.radius))
        else:
            for name, radius, _common in pairs(obj):
                work.append((edge_index(name), radius))
        work = [(index, radius) for index, radius in work if 0 < index <= count and radius > 0]
        if not work:
            return ""
        chamfer = is_hd_chamfer(obj)
        found = [] if chamfer else misfits(shape, work)
        if found:
            from hybriddesign.ops import fillet_fit
            return fillet_fit.describe(found, _named)
        gap = tolerance_gap(shape, obj.Shape)
        if gap is not None:
            return refusal_text(shape, work, gap_status(gap), chamfer=chamfer)
        if _lost(shape, obj.Shape, work):
            return refusal_text(shape, work, _lost_status(shape, obj.Shape), chamfer=chamfer)
    except Exception as exc:
        App.Console.PrintLog("[HD] fillet quality not read for %s: %s\n" % (getattr(obj, "Label", obj), exc))
    return ""


def change_problem(feature, edge_name, radius):
    try:
        base = feature.BaseFeature
        if base is None or base.Shape.isNull():
            return ""
        shape = base.Shape
        chamfer = is_hd_chamfer(feature)
        found = [] if chamfer else misfits(shape, [(edge_index(edge_name), float(radius))])
        if found:
            from hybriddesign.ops import fillet_fit
            return fillet_fit.describe(found, _named)
        if feature.Shape.isNull():
            return ""
        gap = tolerance_gap(shape, feature.Shape)
        if gap is not None:
            work = []
            for name, value, _common in pairs(feature):
                try:
                    work.append((edge_index(name), value))
                except ValueError:
                    continue
            return refusal_text(shape, work, gap_status(gap), chamfer=chamfer)
    except Exception as exc:
        App.Console.PrintLog("[HD] fillet change not checked for %s: %s\n" % (getattr(feature, "Label", feature), exc))
    return ""


RESTORED_UNSOUND = []
RESTORED_KEPT = 20


def say_if_unsound(obj):
    text = quality_problem(obj, exact=False)
    if text:
        doc = getattr(getattr(obj, "Document", None), "Name", "")
        App.Console.PrintLog("[HD] %s was built before HD checked fillets, and the check says: %s. It is kept as it "
                             "was built; change it in its Fillet panel\n" % (obj.Label, text))
        RESTORED_UNSOUND.append((doc, obj.Label, text))
        del RESTORED_UNSOUND[:-RESTORED_KEPT]
    return text


def _off_the_seam(shape, edges, chamfer):
    from hybriddesign.ops import turned_seam
    try:
        found = turned_seam.turned(shape, edges)
        if found is None:
            return None
        built = _direct(found[0], found[1], None, chamfer)
        if built is None and len(set(size for _index, size in edges)) > 1:
            scratch = _Scratch(found[0], chamfer)
            try:
                built = scratch.run(found[1], False)[0]
                built = None if built is None else _document_shape(built)
            finally:
                scratch.close()
        if built is None or turned_seam.implausible(found[0], built, found[1]):
            return None
        log("a fillet that ends on the seam of a round face was built with the seam turned away")
        return built
    except Exception as exc:
        log("the seam was not turned away from the edges: %s: %s" % (type(exc).__name__, exc))
        return None


def _by_radius(shape, edges, chamfer):
    from hybriddesign.ops import turned_seam
    sizes = sorted(set(size for _index, size in edges), reverse=True)
    if len(sizes) < 2:
        return None
    try:
        built = shape
        for size in sizes:
            now = []
            for index, radius in edges:
                if radius == size:
                    left = [index] if built is shape else _left_of(shape.Edges[index - 1], built)
                    if not left:
                        return None
                    now += [(i, size) for i in left if (i, size) not in now]
            built = _direct(built, now, None, chamfer)
            if built is None:
                return None
        if tolerance_gap(shape, built) is not None or turned_seam.implausible(shape, built, edges):
            return None
    except Exception as exc:
        log("the edges were not rounded one radius after the other: %s: %s" % (type(exc).__name__, exc))
        return None
    log("edges of %d radii were rounded one radius after the other" % len(sizes))
    return built


def _left_of(edge, shape):
    box, out = edge.BoundBox, []
    box.enlarge(1e-4)
    for i, piece in enumerate(shape.Edges, 1):
        if piece.Degenerated or not box.isInside(piece.BoundBox):
            continue
        first, last = piece.ParameterRange
        if all(edge.distToShape(Part.Vertex(piece.valueAt(first + (last - first) * at)))[0] < 1e-5 for at in (0.1, 0.5, 0.9)):
            out.append(i)
    return out


def _keeps_its_gap(obj, base):
    return (not getattr(obj.Proxy, "rows_changed", False) and not obj.Shape.isNull()
            and tolerance_gap(base, obj.Shape) is not None)


def _try_plain(shape, edges, known=None, checked=True, chamfer=False, as_built=False):
    result, why = _try_at_once(shape, edges, known, checked, chamfer)
    if not as_built and (result is None or tolerance_gap(shape, result) is not None):
        again = _by_radius(shape, edges, chamfer)
        if again is not None:
            return _document_shape(again), ""
    return result, why


CORNER_TOL = 1e-9


def _at_the_corners_radius(shape, edges):
    corners = [face.Surface.Radius for face in shape.Faces if face.Surface.TypeId == "Part::GeomCylinder"]

    def own(size):
        return min((r for r in corners if 0 < size - r <= CORNER_TOL), default=size)
    exact = [(index, own(size)) for index, size in edges]
    if exact == list(edges):
        return None
    log("a chamfer as large as the corner's radius: worked out %.1e mm smaller than %.12g" % (
        max(a[1] - b[1] for a, b in zip(edges, exact)), max(size for _index, size in edges)))
    return exact


def _flat(shape, edges):
    from hybriddesign.ops import flat_chamfer
    flat = flat_chamfer.build(shape, edges, lambda base, rows: _direct(base, rows, None, True),
                              lambda index, size: _kernel_refuses(shape, index, size, True), _left_of)
    return None if flat is None or tolerance_gap(shape, flat) is not None else _document_shape(flat)


_GAVE_AWAY = [None]


def _lost_status(shape, result):
    return "the kernel lost a part of the body: %.6g mm3 of %.6g left" % (abs(result.Volume), abs(shape.Volume))


def _lost(shape, result, edges):
    from hybriddesign.ops import turned_seam
    if result is None or not turned_seam.impossible(shape, result, edges):
        return False
    _GAVE_AWAY[0] = abs(shape.Volume), abs(result.Volume)
    return True


def _try_at_once(shape, edges, known=None, checked=True, chamfer=False):
    from hybriddesign.ops import turned_seam
    direct = _direct(shape, edges, known, chamfer)
    if direct is None or turned_seam.implausible(shape, direct, edges):
        was = direct
        again = _off_the_seam(shape, edges, chamfer)
        if again is not None:
            direct = again
        if _lost(shape, was, edges) and again is None and checked:
            direct = None
    if direct is not None:
        gap = tolerance_gap(shape, direct) if checked else None
        if gap is not None:
            flat = _flat(shape, edges) if chamfer else None
            return (flat, "") if flat is not None else (None, gap_status(gap))
        return _document_shape(direct), ""
    scratch = _Scratch(shape, chamfer)
    try:
        result, why = scratch.run(edges, checked)
    finally:
        scratch.close()
    if result is not None and turned_seam.implausible(shape, result, edges):
        again = _off_the_seam(shape, edges, chamfer)
        if again is not None:
            return _document_shape(again), ""
        if _lost(shape, result, edges) and checked:
            result, why = None, _lost_status(shape, result)
    if result is None and chamfer:
        exact = _at_the_corners_radius(shape, edges)
        if exact is not None:
            return _try_at_once(shape, exact, known, checked, True)
        flat = _flat(shape, edges)
        if flat is not None:
            return flat, ""
    return (None if result is None else _document_shape(result)), why


LIMIT_BUDGET_S = 0.04
LIMIT_TRIES = 5
LIMIT_LONGEST_S = 0.3
LIMIT_EDGES = 2
LIMIT_RESOLUTION = 0.01


def largest_radius(shape, index, below, budget=LIMIT_BUDGET_S, resolution=LIMIT_RESOLUTION, chamfer=False):
    return radius_search(shape, index, below, budget, resolution, chamfer)[0]


def radius_search(shape, index, below, budget=LIMIT_BUDGET_S, resolution=LIMIT_RESOLUTION, chamfer=False):
    import time
    started = time.perf_counter()
    low, high, tries = 0.0, float(below), 0
    while high - low > resolution:
        spent = time.perf_counter() - started
        if spent >= budget and (tries >= LIMIT_TRIES or spent >= LIMIT_LONGEST_S):
            break
        tries += 1
        middle = (low + high) / 2.0
        if _refused_alone(shape, index, middle, chamfer):
            high = middle
        else:
            low = middle
    return (low if low > 0 else None), high - low <= resolution


CHAMFER_STEPS = 20


def chamfer_sizes(shape, index, below, steps=CHAMFER_STEPS):
    sizes = []
    for k in range(steps - 1, 0, -1):
        size = _floor(float(below) * k / steps)
        if size > 0 and size not in sizes:
            sizes.append(size)
    largest, refused = None, []
    for size in sizes:
        bad = _refused_alone(shape, index, size, True)
        if largest is None:
            if not bad:
                largest = size
        elif bad:
            refused.append(size)
    return largest, refused


def _floor(value, step=LIMIT_RESOLUTION):
    return math.floor(value / step + 1e-9) * step


def _is_fillet(obj):
    try:
        return obj is not None and (obj.TypeId == "PartDesign::Fillet" or is_hd_fillet(obj))
    except Exception:
        return False


def _support(obj):
    if is_hd_fillet(obj):
        return obj.BaseFeature
    base = getattr(obj, "Base", None)
    return base[0] if base else None


def ends_on_fillet(base, shape, index):
    if not _is_fillet(base):
        return None
    under = _support(base)
    if under is None or under.Shape.isNull():
        return None
    try:
        edge = shape.Edges[index - 1]
        known = set((round(v.X, 6), round(v.Y, 6), round(v.Z, 6)) for v in under.Shape.Vertexes)
        for vertex in edge.Vertexes:
            if (round(vertex.X, 6), round(vertex.Y, 6), round(vertex.Z, 6)) not in known:
                return base
    except Exception:
        return None
    return None


def refusal_text(shape, edges, why="", base=None, chamfer=False):
    word, value, letter = noun(chamfer)
    values = "sizes" if chamfer else "radii"
    verb = "chamfer" if chamfer else "round"
    culprits = []
    if why == INVALID_SOLID:
        return ("The kernel produced an invalid %s for %s. "
                "Change the %s or select another edge; the model was not changed."
                % (word, _named(edges, letter=letter), value))
    if why == MISFIT and not chamfer:
        from hybriddesign.ops import fillet_fit
        found = misfits(shape, edges)
        if found:
            return fillet_fit.describe(found, _named)
    if why and why.startswith(TOLERANCE_GAP):
        radii = set(round(float(radius), 9) for _index, radius in edges)
        corner = ("; where %ss of different %s meet at a corner the kernel fills the corner with a patch that "
                  "does not fit - give the edges that meet there one %s" % (word, values, value)
                  if len(radii) > 1 else "")
        return ("cannot %s %s: %s, so the %s is not built (%s mm is allowed) - change the %s or select "
                "other edges%s" % (verb, _named(edges, letter=letter), why, word, _mm(GAP_LIMIT), value, corner))
    if len(edges) > 1 and len(edges) <= DIAGNOSE_LIMIT:
        culprits = [(index, radius) for index, radius in edges
                    if _refused_alone(shape, index, radius, chamfer)]
    named = _named(culprits or edges, letter=letter)
    if culprits or len(edges) == 1:
        message = "cannot build the %s for %s - change the %s or select another edge" % (word, named, value)
        notes = []
        for index, radius in (culprits or edges)[:LIMIT_EDGES]:
            refused = []
            complete = True
            if chamfer:
                limit, refused = chamfer_sizes(shape, index, radius)
            else:
                limit, complete = radius_search(shape, index, radius)

            head = ("%s %s mm" % ("at" if refused else "up to", _mm(_floor(limit)))) if limit is not None else ""
            tail = (", not at every smaller size (refused at %s-%s mm)" % (_mm(min(refused)), _mm(max(refused)))
                    if refused else "")
            under = ends_on_fillet(base, shape, index)
            if under is not None:
                note = "Edge%d ends on the rounded surfaces of %s" % (index, under.Label)
                if limit is not None:
                    note += " and builds %s there%s" % (head, tail)
                if not chamfer:
                    note += ("; rounded in one operation with the edges of %s it is not capped - press "
                             "'Add to %s' in the Fillet panel" % (under.Label, under.Label))
            elif limit is not None:
                note = "Edge%d builds %s%s" % (index, head, tail)
            elif chamfer:
                sizes = [s for s in (_floor(float(radius) * k / CHAMFER_STEPS) for k in range(CHAMFER_STEPS - 1, 0, -1))
                         if s > 0]
                note = ("Edge%d does not build at any size tried, %s mm down to %s mm" % (index, _mm(sizes[0]), _mm(sizes[-1]))
                        if sizes else "Edge%d does not build at a smaller size" % index)
            elif complete:
                note = "Edge%d does not build at any radius down to %s mm" % (index, _mm(LIMIT_RESOLUTION))
            else:
                note = "Edge%d: no smaller radius that builds was found in time" % index
            notes.append(note)
        if notes:
            message += " (%s)" % "; ".join(notes)
    elif len(edges) > NAMED_LIMIT:
        message = ("cannot %s these %d edges together: %s - change the %s or select "
                   "a different set of edges" % (verb, len(edges), named, values))
    else:
        message = ("cannot %s %s together - change the %s or select a different set "
                   "of edges" % (verb, named, values))
    if why and why not in ("Valid", "Touched") and GENERIC_KERNEL_STATUS not in why:
        message += " [kernel: %s]" % why
    return message


def build(obj, used=None):
    chamfer = is_hd_chamfer(obj)
    base = obj.BaseFeature
    if base is None:
        raise FilletRefused("there is no base feature to %s" % ("chamfer" if chamfer else "round"))
    shape = base.Shape
    if shape.isNull():
        raise FilletRefused("%s has no shape to round" % base.Label)
    known = edge_id.index(shape)
    work = rows(obj, shape, known)
    if not work:
        return shape.copy()
    count = _edge_count(shape)
    edges, bad, seen, away = [], [], set(), []
    for row in work:
        gone = gone_with(obj, row)
        if gone is not None:
            away.append(gone[0])
            continue
        if row.broken:
            bad.append(row)
            continue
        try:
            index = edge_index(row.current)
        except ValueError:
            bad.append(row)
            continue
        if index > count:
            bad.append(row)
            continue
        if row.radius <= 0:
            raise FilletRefused("the %s of %s must be greater than zero" % (noun(chamfer)[1], row.stored))
        if index in seen:
            continue
        seen.add(index)
        edges.append((index, row.radius))
    if bad:
        shown = ", ".join("%s (%s)" % (row.stored, row.why) for row in bad[:NAMED_LIMIT])
        if len(bad) > NAMED_LIMIT:
            shown += " and %d more" % (len(bad) - NAMED_LIMIT)
        raise FilletRefused("%s no longer %s an edge of %s - re-pick %s in the %s panel "
                            "(nothing was rounded in %s place)"
                            % (shown, "names" if len(bad) == 1 else "name", base.Label,
                               "it" if len(bad) == 1 else "them", "Chamfer" if chamfer else "Fillet",
                               "its" if len(bad) == 1 else "their"))
    _say_away(obj, away)
    if used is not None:
        used.extend(work)
    if not edges:
        return shape.copy()
    shape = geometry.unnamed_same(shape)
    through = bool(getattr(obj, "RoundThroughHoles", False)) and not chamfer

    _GAVE_AWAY[0] = None
    result, why = try_build(shape, edges, known, through=through, checked=False, chamfer=chamfer,
                            as_built=_keeps_its_gap(obj, base.Shape))
    if result is not None and _GAVE_AWAY[0] and obj.Shape.isNull() and _lost(shape, result, edges):
        result, why = None, _lost_status(shape, result)
    if result is not None:
        _say_lost(obj, shape, result, edges)
        return result
    raise FilletRefused(refusal_text(shape, edges, why, base, chamfer=chamfer))


_said = {}


def _say_lost(obj, shape, result, edges):
    from hybriddesign.ops import turned_seam
    if _GAVE_AWAY[0] is None:
        return
    before, after = _GAVE_AWAY[0]
    if turned_seam.impossible(shape, result, edges):
        App.Console.PrintWarning("[HD] %s: the kernel loses %.6g of the %.6g mm3 of the part here. It is left as it was built: "
                                 "change its size or its edges\n" % (obj.Label, before - after, before))
    elif not obj.Shape.isNull() and turned_seam.impossible(shape, obj.Shape, edges):
        App.Console.PrintWarning("[HD] %s: its body had lost %.6g of the %.6g mm3 of the part and is built right now: "
                                 "look at the part again\n" % (obj.Label, before - abs(obj.Shape.Volume), before))


def _say_away(obj, away):
    key, now = (obj.Document.Name, obj.Name), sorted(away)
    if _said.get(key, []) != now:
        _said[key] = now
        if now:
            log("%s: %d edge%s went with %s; the others stay as they are" % (
                obj.Label, len(now), "" if len(now) == 1 else "s", ", ".join(dict.fromkeys(now))))


def _document_shape(shape):
    import Part
    plain = Part.Shape()
    plain.importBrepFromString(shape.exportBrepToString())
    return plain


def keep_visible(obj):
    try:
        if not obj.Shape.isNull():
            return False
        base = obj.BaseFeature
        if base is None or base.Shape.isNull():
            return False
        obj.Shape = base.Shape.copy()
        return True
    except Exception:
        return False


class HDFillet:
    def __init__(self, obj, radius=1.0):
        self.ensure_properties(obj)
        obj.Radius = radius
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Radius" not in have:
            obj.addProperty("App::PropertyLength", "Radius", "Fillet",
                            "Common radius: every edge whose own radius is 0 uses it")
        if "EdgeNames" not in have:
            obj.addProperty("App::PropertyStringList", "EdgeNames", "Fillet",
                            "Edges to round, named in the base feature's numbering")
        if "EdgeRadii" not in have:
            obj.addProperty("App::PropertyFloatList", "EdgeRadii", "Fillet",
                            "Own radius of each edge, aligned with EdgeNames; 0 = common radius")
        if "EdgeLinks" not in have:
            obj.addProperty("App::PropertyLinkSubList", "EdgeLinks", "Fillet",
                            "The picked edges as references FreeCAD renames on a rebuild")
        if "EdgeSigs" not in have:
            obj.addProperty("App::PropertyStringList", "EdgeSigs", "Fillet",
                            "Geometry that identifies each picked edge when a name no longer does")
        if "EdgeIds" not in have:
            obj.addProperty("App::PropertyStringList", "EdgeIds", "Fillet",
                            "The name FreeCAD's element map gives each picked edge")
        if "EdgeMakers" not in have:
            obj.addProperty("App::PropertyStringList", "EdgeMakers", "Fillet",
                            "The ID of the operation that made each picked edge")
        if "RoundThroughHoles" not in have:
            obj.addProperty("App::PropertyBool", "RoundThroughHoles", "Fillet",
                            "Holes and cut-outs in the fillet's way are cut through it, as if made after it: one "
                            "smooth fillet, each hole keeps its edge. Off: the fillet runs round them")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Fillet",
                            "Marks a HybridDesign fillet")
        if obj.HDKind not in (KIND, CHAMFER_KIND):
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)
        for machine in ("EdgeLinks", "EdgeSigs", "EdgeIds", "EdgeMakers"):
            if "ReadOnly" not in obj.getEditorMode(machine):
                obj.setEditorMode(machine, 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)
        if obj.EdgeNames:
            edit_rows(obj)
        say_if_unsound(obj)

    def onChanged(self, obj, prop):
        if prop == "BaseFeature":
            new_base.base_changed(obj)
        elif prop in ("Radius", "EdgeRadii", "EdgeNames") and not App.isRestoring():
            self.rows_changed = True

    def execute(self, obj):
        _QUIET.release()
        try:
            new_base.bring(obj)
            used = []
            shape = build(obj, used)
            if used:
                settle(obj, used)
                element_names.give(obj, shape, *naming(obj, used))
            else:
                obj.Shape = shape
            self.rows_changed = False
        except FilletRefused:
            keep_visible(obj)

            _QUIET.hold()
            raise
        except Exception:
            keep_visible(obj)
            raise

    def dumps(self):
        return None

    def loads(self, state):
        return None
