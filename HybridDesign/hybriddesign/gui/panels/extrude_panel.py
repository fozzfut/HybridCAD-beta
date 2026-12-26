# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Extrude."""
import contextlib
import re
import time

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import context, extrude, geometry, placed, progress, regions, shared_cut, visibility
from hybriddesign.gui import adaptive, formula_box, gpu_csg, linked, preview, see_through, selection
from hybriddesign.gui.preview_source import GeometrySource
from hybriddesign.gui.panels.column_work import ColumnWork
from hybriddesign.gui.panels.gpu_cut import GpuCut
from hybriddesign.gui.panels.base import (BasePanel, PickerField, Section, SegmentedChoice, icon_combo,
                                          quantity_box, icon as base_icon, set_item_icon)

SKETCH_TYPE = "Sketcher::SketchObject"
REGION_ELEMENT = "Region"


CLICK_WINDOW = 0.5
PREVIEW_MS = 120
DRAG_PAUSE_MS = 250


def hd_icon(name):
    return base_icon(name)


class IndexedChoice(SegmentedChoice):
    def currentIndex(self):
        value = self.value()
        return self.values.index(value) if value in self.values else 0

    def setCurrentIndex(self, index):
        if 0 <= index < len(self.values):
            self.set_value(self.values[index])

            self.changed.emit(self.values[index])


def segmented(options):
    return IndexedChoice(list(options))


DIRECTION_BUTTONS = [
    ("One Side", "One Side: the material grows one way from the profile", "HD_Extrude"),
    ("Two Sides", "Two Sides: its own distance each way", "HD_PressPull"),
    ("Symmetric", "Symmetric: the same amount each way about the profile", "HD_Mirror"),
]
DIRECTIONS = [b[0] for b in DIRECTION_BUTTONS]
DIRECTION_CODES = ["one", "two", "symmetric"]

MEASUREMENT_BUTTONS = [
    ("Half Length", "Half Length: the distance is measured from the profile to one end"),
    ("Whole Length", "Whole Length: the distance is the total, split evenly about the profile"),
]

START_BUTTONS = [
    ("Profile Plane", "Profile Plane: the extrude starts on the profile"),
    ("Offset", "Offset: the extrude starts this far from the profile plane, along its normal"),
]
START_OFFSET = 1

EXTENT_BUTTONS = [
    ("Distance", "Distance: a length you type", "HD_Sketch_Dimension"),
    ("To Object", "To Object: up to the face or body you pick", "HD_TangentPlane"),
    ("All", "All: through everything in the way", "HD_SplitBody"),
]
EXTENTS = [b[0] for b in EXTENT_BUTTONS]
EXTENT_CODES = ["distance", "to_object", "all"]
EXTENT_ALL = EXTENT_CODES.index("all")


OPERATION_ROWS = [
    ("Join", "Part_Fuse"),
    ("Cut", "Part_Cut"),
    ("Intersect", "Part_Common"),
    ("New Body", "HD_NewBody"),
    ("New Component", "HD_NewComponent"),
]
OPERATIONS = [r[0] for r in OPERATION_ROWS]
OPERATION_CODES = ["join", "cut", "intersect", "new_body", "new_component"]
OPERATION_INTERSECT = OPERATION_CODES.index("intersect")
OPERATION_CUT = OPERATION_CODES.index("cut")
OPERATION_JOIN = OPERATION_CODES.index("join")


VALUE_ROWS = ("operation", "extent", "direction", "measurement", "start")
VALUE_BOXES = ("distance", "distance2", "taper", "to_offset", "start_offset")


PROFILES_FROM_ONE = "Profiles must come from one sketch or one body, not from %s"


def sentence(message, hint=""):
    return "%s. %s" % (message.rstrip().rstrip("."), hint) if hint else message


def _mm(value):
    value = 0.0 if abs(value) < 5e-4 else float(value)
    return ("%.2f" % value).rstrip("0").rstrip(".")


INNER_FACE = "InternalFace"


def inner_face(path):
    last = str(path or "").split(".")[-1]
    return int(last[len(INNER_FACE):]) if last.startswith(INNER_FACE) and last[len(INNER_FACE):].isdigit() else 0


class RegionPick(selection.Pick):
    __slots__ = ("seed", "signature", "area")

    def __init__(self, sketch, region):
        super().__init__(sketch, sketch, REGION_ELEMENT, "", None)
        self.seed = App.Vector(region.seed.x, region.seed.y, 0.0)
        self.signature = tuple(region.signature)
        self.area = float(region.area)

    def __repr__(self):
        return "RegionPick(%s, %.4f mm2)" % (getattr(self.owner, "Label", None), self.area)


class ProfilesField(PickerField):
    containers = False
    datums = False

    def __init__(self, panel, title="Profiles"):
        super().__init__(panel, title, multiple=True, kinds=("Face", "Wire", ""),
                         owner_types=(SKETCH_TYPE, "PartDesign::SubShapeBinder"))

        self.added_at = []

    def region_picks(self, sketch=None):
        return [p for p in self.items if isinstance(p, RegionPick)
                and (sketch is None or p.owner.Name == sketch.Name)]

    def _keep_only(self, sketch, regions_kept):
        self.items = [p for p in self.items
                      if p.owner.Name != sketch.Name or isinstance(p, RegionPick) == regions_kept]

    def add_region(self, sketch, region, refresh=True):
        if any(p.signature == tuple(region.signature) for p in self.region_picks(sketch)):
            return False
        self._keep_only(sketch, True)
        pick = RegionPick(sketch, region)
        self.items.append(pick)
        self._remember(pick)
        if refresh:
            self.refresh()
        return True

    def toggle_region(self, sketch, region):
        for p in self.region_picks(sketch):
            if p.signature == tuple(region.signature):
                self.items.remove(p)
                self.refresh()
                return False
        self.add_region(sketch, region)
        return True

    @staticmethod
    def _one_profile(sketch):
        return (len(regions.regions(sketch)) == 1 and extrude.profile_problem(sketch, []) is None
                and extrude.region_seeds(sketch, []) is None)

    @staticmethod
    def _clicked_at(sketch, pick):
        if pick.point is None:
            return None
        way = "".join(part + "." for part in (pick.path or "").split(".")[:-1] if part and not part.startswith(";"))
        place = pick.root.getSubObject(way, retType=3) if way else geometry.global_placement(sketch)
        return place.inverse().multVec(App.Vector(pick.point))

    def _region_clicked(self, sketch, pick):
        area = sketch.InternalShape.getElement("Face%d" % inner_face(pick.path))
        point = self._clicked_at(sketch, pick)
        if point is None or not area.isInside(point, 1e-3, True):
            point = regions.inner_point(area)
        return regions.region_at(sketch, point, references=True)

    def add_pick(self, pick, refresh=True):
        owner = getattr(pick, "owner", None)
        if isinstance(pick, RegionPick):
            found = regions.region_at(owner, pick.seed, references=True)
            return self.add_region(owner, found, refresh) if found is not None else False
        if owner is not None and owner.TypeId == SKETCH_TYPE and inner_face(pick.path) and not self._one_profile(owner):
            found = self._region_clicked(owner, pick)
            if found is not None:
                return self.add_region(owner, found, refresh)
        if owner is not None and owner.TypeId == SKETCH_TYPE and str(pick.element).startswith("Edge"):
            point = self._clicked_at(owner, pick)
            plain = regions.regions_of_edge(owner, pick.element, point)
            whole = len(plain) == 1 and self._one_profile(owner)

            found = [] if whole else regions.regions_of_edge(owner, pick.element, point, references=True)
            if found and not whole:
                for region in found:
                    self.add_region(owner, region, refresh=False)
                if refresh:
                    self.refresh()
                return True
        normal = self._normalize(pick)
        if normal is not None and normal.owner.TypeId == SKETCH_TYPE:
            self._keep_only(normal.owner, False)
        count = len(self.items)
        ok = super().add_pick(pick, refresh)
        if ok and len(self.items) > count:
            self._remember(self.items[-1])
        return ok

    def batch_key(self, pick):
        if isinstance(pick, RegionPick):
            return pick.owner.Name, REGION_ELEMENT, pick.signature
        owner = getattr(pick, "owner", None)
        if owner is not None and owner.TypeId == SKETCH_TYPE and (
                str(pick.element).startswith("Edge") or inner_face(pick.path)):
            return None
        return super().batch_key(pick)

    def _remember(self, pick):
        self.added_at = [(other, when) for other, when in self.added_at
                         if any(other is item for item in self.items)]
        self.added_at.append((pick, time.time()))

    def _added(self, pick):
        for other, when in self.added_at:
            if other is pick:
                return when
        return 0.0

    def take_back_since(self, moment):
        kept = [p for p in self.items if isinstance(p, RegionPick) or self._added(p) < moment]
        if len(kept) != len(self.items):
            self.items = kept
            self.refresh()
            return True
        return False

    def refresh(self):
        super().refresh()

        hook = getattr(self.panel, "refresh_region_hover", None)
        if hook is not None:
            try:
                hook()
            except Exception:
                pass

    def _text(self):
        parts = []
        for p in self.items:
            if isinstance(p, RegionPick):
                parts.append("%s : region %s mm2" % (p.owner.Label, _mm(p.area)))
            else:
                parts.append("%s%s" % (p.owner.Label, (" : " + p.element) if p.element else ""))
        return ", ".join(parts)


class StaticFacePick(selection.Pick):
    __slots__ = ("shape",)

    def __init__(self, pick, shape):
        super().__init__(pick.root, pick.owner, pick.element, pick.path, pick.point)
        self.shape = shape

    @property
    def ref(self):
        return self.shape

    def __repr__(self):
        return "StaticFacePick(%s, %s)" % (getattr(self.owner, "Label", None), self.element)


def profiles_field(panel):
    field = ProfilesField(panel)
    panel.fields.append(field)
    return field


def stretch_rows(frame0, frame1):
    from hybriddesign.gui import preview as _preview
    p0, f0, ahead0, behind0 = frame0
    p1, f1, ahead1, behind1 = frame1
    if None in (ahead0, behind0, ahead1, behind1):
        return None
    f0, f1 = App.Vector(f0), App.Vector(f1)
    if f0.Length < 1e-12 or f1.Length < 1e-12 or f0.cross(f1).Length > 1e-9 * f0.Length * f1.Length:
        return None
    f0.normalize()
    f1.normalize()
    ends = sorted((App.Vector(p1) + f1 * (sign * length) - App.Vector(p0)).dot(f0)
                  for sign, length in ((-1.0, float(behind1)), (1.0, float(ahead1))))
    return _preview.stretch_rows(p0, f0, (-float(behind0), float(ahead0)), ends)


def picked_inputs(field):
    return tuple((p.owner.Document.Name, p.owner.Name, p.element,
                  tuple(p.seed) if isinstance(p, RegionPick) else None)
                 for p in field.items)


def profile_argument(field):
    if not field.items:
        raise HDError("Pick a profile: a sketch, its regions or faces")
    owners = profile_owners(field)
    if len(owners) > 1:
        raise HDError(PROFILES_FROM_ONE % ", ".join(o.Label for o in owners), "Extrude each sketch or body on its own")
    first = field.first
    picked = [p for p in field.items if isinstance(p, RegionPick)]
    if picked:
        return (first.owner, [App.Vector(p.seed) for p in picked])
    subs = [p.element for p in field.items if p.element]
    if subs:
        return (first.owner, subs)
    return first.owner


def profile_owners(field):
    owners = []
    for p in field.items:
        if all(p.owner.Name != o.Name for o in owners):
            owners.append(p.owner)
    return owners


def selection_sub(pick):
    path = pick.path or ""
    element = pick.element or ""

    if not element or path.endswith(element) or selection.element_name(path.split(".")[-1]) is not None:
        return path
    if path and not path.endswith("."):
        path += "."
    return path + element


def reopen_extrude(values, reason=None):
    import FreeCADGui as Gui
    from hybriddesign.gui.panels import base
    try:
        Gui.Selection.clearSelection()
        for doc_name, root_name, sub in values.get("profile") or []:
            Gui.Selection.addSelection(doc_name, root_name, sub)
        Gui.runCommand("HD_Extrude", 0)
        panel = base.active_panel()
        if panel is None or not isinstance(panel, ExtrudePanel):
            return False
        set_again(panel, values)
        lost = bool(values.get("profile")) and not (panel.profile.items or [])
        if lost:
            App.Console.PrintLog("[HD] Extrude opened again without its profile: %s did not select\n"
                                 % ", ".join(sub for _d, _r, sub in values.get("profile") or []))
        if reason:
            panel._reported_refusal = reason
            panel.set_status(reason + (" - pick the profile again" if lost else ""), error=True)
        return True
    except Exception as exc:
        App.Console.PrintError("[HD] Extrude could not be opened again: %s\n" % exc)
        return False


def set_again(panel, values):
    if values.get("to_object"):
        panel.to_object.items = list(values["to_object"])
        panel.to_object.refresh()
    for name in VALUE_ROWS:
        if name in values:
            getattr(panel, name).setCurrentIndex(values[name])
    panel.operation_taken = panel.operation_taken or "operation" in values
    for name in VALUE_BOXES:
        if name in values:
            getattr(panel, name).hd_set(values[name])
    if panel.flip.isChecked() != bool(values.get("flip")):
        panel.flip.setChecked(bool(values.get("flip")))
    panel.schedule_preview()


def hide_profile_sketch(profile):
    obj = profile[0] if isinstance(profile, tuple) else profile
    if getattr(obj, "TypeId", "") != SKETCH_TYPE:
        return False
    try:
        if not visibility.enabled() or not obj.ViewObject.Visibility:
            return False
        obj.ViewObject.Visibility = False
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch not hidden: %s\n" % exc)
        return False


class RegionClicks(object):
    _click_view = None
    _click_cb = None
    _region_clicked_at = 0.0
    _region_taken = False

    def show(self):
        super().show()
        self.install_region_clicks()
        self.follow_region_hover()

    def cleanup(self):
        self.remove_region_clicks()
        self.release_region_hover()
        try:
            super().cleanup()
        except AttributeError:
            pass

    def follow_region_hover(self):
        try:
            from hybriddesign.gui import region_hover
            region_hover.follow("panel", self.region_click_sketches, self.picked_regions)
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] region highlight not started: %s\n" % exc)
            return False

    def release_region_hover(self):
        try:
            from hybriddesign.gui import region_hover
            region_hover.release("panel")
            return True
        except Exception:
            return False

    def refresh_region_hover(self):
        try:
            from hybriddesign.gui import region_hover
            return region_hover.refresh("panel")
        except Exception:
            return False

    def picked_regions(self):
        out = []
        for pick in self.profile.region_picks():
            try:
                region = regions.region_at(pick.owner, pick.seed, references=True)
            except Exception:
                region = None
            if region is not None:
                out.append((pick.owner, region))
        return out

    def install_region_clicks(self):
        try:
            if self._click_cb is not None:
                return True

            gdoc = Gui.getDocument((self.view_doc or self.doc).Name)
            view = getattr(gdoc, "ActiveView", None) if gdoc is not None else None
            if view is None or not hasattr(view, "addEventCallback"):
                return False
            self._click_cb = view.addEventCallback("SoMouseButtonEvent", self._on_view_click)
            self._click_view = view
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] region clicks unavailable: %s\n" % exc)
            return False

    def remove_region_clicks(self):
        view, cb = self._click_view, self._click_cb
        self._click_view = self._click_cb = None
        if view is not None and cb is not None:
            try:
                view.removeEventCallback("SoMouseButtonEvent", cb)
            except Exception:
                pass
        return True

    def region_clicks_installed(self):
        return self._click_cb is not None

    def region_click_sketches(self):
        from hybriddesign.gui import region_hover
        first = [p.owner for p in self.profile.items if getattr(p.owner, "TypeId", "") == SKETCH_TYPE]
        out = region_hover.visible_sketches(self.doc, first)
        if self.may_adopt_part_file():
            key = (self.doc.Name, getattr(self._source, "_revision", None))
            cached = getattr(self, "_shown_sketches", None)
            if cached is None or cached[0] != key:
                try:
                    shown = [d for d in self.doc.getDependentDocuments(False) if d is not self.doc]
                except Exception:
                    shown = []
                found = []
                for d in shown:
                    found.extend(region_hover.visible_sketches(d))
                cached = self._shown_sketches = (key, found)
            names = set(s.FullName for s in out)
            out.extend(s for s in cached[1] if s.FullName not in names)
        return out

    def region_frame(self, sketch):
        from hybriddesign.gui import region_hover
        return region_hover.shown_frame(sketch, self.view_doc or self.doc)

    def region_under(self, origin, direction):
        from hybriddesign.gui import region_hover
        return region_hover.region_under(self.region_click_sketches(), origin, direction, self.region_frame)

    @staticmethod
    def view_ray(view, x, y):
        from hybriddesign.gui import region_hover
        return region_hover.view_ray(view, x, y)

    def _on_view_click(self, info):
        try:
            if self._finished or self.active_field is not self.profile:
                return
            from hybriddesign import kernel_gate
            if kernel_gate.busy():
                kernel_gate.deferred("click")
                return
            if info.get("Button") != "BUTTON1" or info.get("State") != "DOWN":
                return
            self._region_taken = False
            x, y = info.get("Position", (0, 0))[:2]
            view = self._click_view
            handle_under = getattr(self, "handle_under", None)
            if handle_under is not None and handle_under(view, x, y):
                return

            element = None
            try:
                from hybriddesign.gui import sketch_pick
                if sketch_pick.active():
                    element = sketch_pick.sketch_element_at(view, x, y)
            except Exception as exc:
                App.Console.PrintLog("[HD] region click: sketch element not asked (%s)\n" % exc)
            if element is not None and element[0].Document is self.doc:
                return
            try:
                hit = view.getObjectInfo((x, y))
            except Exception:
                hit = None
            if hit and str(hit.get("Component", "")).startswith(("Edge", "Vertex")):
                obj = self.doc.getObject(str(hit.get("Object", "")))
                if obj is not None and obj.TypeId == SKETCH_TYPE:
                    return
            origin, direction = self.view_ray(view, x, y)
            found = self.region_under(origin, direction)
            if found is None:
                return
            sketch, region = found
            if sketch.Document is not self.doc:
                if not self.adopt_part_file(sketch.Document, body=context.body_of(sketch)):
                    return
                sketch = self.doc.getObject(sketch.Name)
                region = (regions.region_at(sketch, App.Vector(region.seed.x, region.seed.y, 0.0), references=True)
                          if sketch else None)
                if region is None:
                    return
                found = sketch, region
            moment = time.time()
            self._region_clicked_at, self._region_taken = moment, True
            self.profile.toggle_region(*found)
            self.profile.take_back_since(moment - CLICK_WINDOW)
            QtCore.QTimer.singleShot(0, Gui.Selection.clearSelection)
            self.refresh_region_hover()
            self.selection_changed()
        except Exception as exc:
            App.Console.PrintLog("[HD] region click skipped: %s\n" % exc)

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if self.active_field is self.profile and (self._region_taken and inner_face(sub_name)
                                                  or time.time() - self._region_clicked_at < CLICK_WINDOW):
            obj = self.doc.getObject(obj_name) if obj_name else None
            if not (obj is not None and obj.TypeId == SKETCH_TYPE) or inner_face(sub_name):
                QtCore.QTimer.singleShot(0, Gui.Selection.clearSelection)
                return
        return super().addSelection(doc_name, obj_name, sub_name, pnt)

    def pick_point(self, sketch, point, local=True):
        p = App.Vector(point) if local else regions.to_local(sketch, point)
        region = regions.region_at(sketch, p, references=True)
        if region is None:
            problem = regions.seeds_problem(sketch, [p], True) or ("Nothing to pick there", "")

            self.set_status(sentence(*problem), error=True, report=False)
            return None
        self.profile.toggle_region(sketch, region)
        self.refresh_region_hover()
        self.selection_changed()
        return region


def target_key(target):
    if not placed.is_placed(target):
        return target.Name
    body = placed.body_of(target)
    frame = target.frame if placed.is_placed(target) else App.Placement()
    return "%s#%s@%s" % (body.Document.Name, body.Name,
                         ",".join("%.6f" % v for v in tuple(frame.Base) + tuple(frame.Rotation.Q)))


def _component_label(occ, view_doc):
    if occ.body.Document is view_doc:
        links = [o for o in [occ.root] + occ.root.getSubObjectList(occ.path or "") if o is not None
                 and o.TypeId in ("App::Link", "App::LinkPython")]
        return links[-1].Label if links else occ.body.Label
    last = None
    path = occ.path or ""
    end = path.find(".")
    while end >= 0:
        try:
            obj = occ.root.getSubObject(path[:end + 1], retType=1)
        except Exception:
            obj = None
        if obj is None or obj.Document is not view_doc:
            break
        last = obj
        end = path.find(".", end + 1)
    return (last or occ.via or occ.root).Label


def row_name(body, place=None):
    home = context.component_of(body)
    if place is None or place == body.Label:
        place = home.Label if home is not None and not context.is_assembly(home) else None
    if place is None or place == body.Label:
        return body.Label
    if re.fullmatch(r"Body\s*\d*", body.Label) and (home is None or len(context.bodies_in(home, recursive=False)) < 2):
        return place
    return "%s: %s" % (place, body.Label)


def cut_candidates(profile_doc, view_doc, picks=(), plain=False):
    from hybriddesign.ops import absorbed
    gone = {}
    out = []
    for target, text in _cut_candidates_all(profile_doc, view_doc, picks):
        body = placed.body_of(target)
        try:
            doc = body.Document
            if doc.Name not in gone:
                gone[doc.Name] = absorbed.absorbed_map(doc)
            if body.Name in gone[doc.Name]:
                continue
        except Exception:
            pass
        out.append((target, text))
    if plain and (view_doc is None or view_doc is profile_doc):
        try:
            for obj, shape in linked.shown_plain_parts(profile_doc):
                out.append((placed.Plain(obj, shape), obj.Label))
        except Exception as exc:
            App.Console.PrintLog("[HD] the parts that are no bodies could not be listed: %s\n" % exc)
    return out


def _alive(target):
    try:
        body = placed.body_of(target)
        return body.Document.getObject(body.Name) is not None
    except Exception:
        return False


def _own_bodies(doc, picks, occurrences=None):
    drawn_in = set(b.Name for b in (context.body_of(p.owner) for p in list(picks or [])[:1]) if b is not None)
    shown = None if occurrences is None else set(o.body.Name for o in occurrences if o.body.Document is doc)
    return [b for b in context.all_bodies(doc)
            if b.Name in drawn_in or (linked.is_shown(b) if shown is None else b.Name in shown)]


def _cut_candidates_all(profile_doc, view_doc, picks=()):
    view_doc = view_doc or profile_doc
    if view_doc is profile_doc:
        try:
            others = [d for d in view_doc.getDependentDocuments(False) if d is not view_doc]
        except Exception:
            others = [None]
        copies = linked.links_own_bodies(view_doc)
        if not others and not copies:
            return [(b, row_name(b)) for b in _own_bodies(profile_doc, picks)]
    try:
        occurrences = linked.reachable_bodies(view_doc)
    except Exception as exc:
        App.Console.PrintLog("[HD] the assembly's bodies could not be listed: %s\n" % exc)
        occurrences = []
    if view_doc is profile_doc and not copies and not linked.shows_other_files(view_doc, occurrences):
        return [(b, row_name(b)) for b in _own_bodies(profile_doc, picks)]
    frame = linked.doc_frame(profile_doc, view_doc, picks, occurrences)
    if frame is None:
        return [(b, row_name(b)) for b in _own_bodies(profile_doc, picks)]
    out, keys = [], set()
    for target, text, _occ in _placed_targets(occurrences, frame, profile_doc, view_doc):
        key = target_key(target)
        if key in keys:
            continue
        keys.add(key)
        out.append((target, text))
    if view_doc is profile_doc and not placed.is_identity(frame, 1e-7):
        return out

    shown = set(occ.body.Name for occ in occurrences if occ.body.Document is profile_doc)
    for b in _own_bodies(profile_doc, picks, occurrences):
        key = target_key(b)
        if key not in keys and b.Name not in shown:
            keys.add(key)
            out.append((b, row_name(b)))
    return out


def _placed_targets(occurrences, frame, profile_doc, view_doc):
    inverse = frame.inverse()
    for occ in occurrences:
        to_profile = inverse.multiply(occ.frame)
        if occ.body.Document is profile_doc and placed.is_identity(to_profile, 1e-7):
            where = _component_label(occ, view_doc) if occ.body.Document is view_doc else None
            yield occ.body, row_name(occ.body, where), occ
        else:
            where = _component_label(occ, view_doc)
            target = placed.Placed(occ.body, to_profile, where, occurrence=(occ.root, occ.path))
            yield target, row_name(occ.body, where), occ


def bodies_here(panel):
    picks = [p for p in panel.profile.items if getattr(p, "root", None) is not None]
    rows = cut_candidates(panel.doc, panel.view_doc or panel.doc, picks)
    return set(t.Name for t, _text in rows if not placed.is_placed(t))


def _shape_picks(panel):
    field = getattr(panel, "profile", None)
    return [p for p in (panel.axis if field is None else field).items if getattr(p, "root", None) is not None]


def copy_place(panel):
    if panel.view_doc is not None:
        return None
    place = linked.doc_frame(panel.doc, panel.doc, _shape_picks(panel))
    return None if placed.is_identity(place, 1e-7) else place


def makes_component_beside(panel):
    return panel._operation() == "new_component" and panel.view_doc is not None and panel.view_doc is not panel.doc


def component_place(panel):
    if panel.view_doc is None or panel.view_doc is panel.doc:
        return {}
    frame = linked.doc_frame(panel.doc, panel.view_doc, _shape_picks(panel))
    if frame is None:
        raise HDError("%s is not shown in %s, so a new component has no place there" % (panel.doc.Label, panel.view_doc.Label))
    if panel.ctx.get("tx") is not None:
        panel.ctx["tx"].include(panel.view_doc)
    return {"into": context.active_component(panel.view_doc), "place": App.Placement(frame)}


class Places(dict):
    unshown = None


def all_places(profile_doc, view_doc, picks=()):
    view_doc = view_doc or profile_doc
    try:
        if not [d for d in view_doc.getDependentDocuments(False) if d is not view_doc] \
                and not linked.links_own_bodies(view_doc):
            return {}
        occurrences = linked.reachable_bodies(view_doc, visible_only=False)
        frame = linked.doc_frame(profile_doc, view_doc, picks, occurrences)
    except Exception as exc:
        App.Console.PrintLog("[HD] the places of the assembly's parts could not be listed: %s\n" % exc)
        return {}
    if frame is None:
        return {}
    from hybriddesign.gui import occurrence_only
    out, keys = Places(), set()
    out.unshown = occurrence_only.Unshown(view_doc, occurrences)
    for target, _text, occ in _placed_targets(occurrences, frame, profile_doc, view_doc):
        key = target_key(target)
        if key in keys:
            continue
        keys.add(key)
        body = placed.body_of(target)
        fixed = body.Document is view_doc and not linked.through_link(occ.root, occ.path)
        if fixed and (not body.Visibility or linked.is_source(body)):
            continue
        out.setdefault((body.Document.Name, body.Name), []).append(
            shared_cut.Place(target, (occ.root, occ.path), False, profile_here=not placed.is_placed(target),
                             fixed=fixed))
    return out


class ExtrudePanel(GpuCut, RegionClicks, BasePanel):
    title = "Extrude"
    converts_external = True

    def build(self, form):
        self.ghost = preview.Ghost()
        self.ghost.home = (getattr(self, "view_doc", None) or self.doc).Name
        self.gpu_init()

        self.see = see_through.SeeThrough()
        self.ghost.on_clear = see_through.chained(self.ghost.on_clear, self.see)
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(PREVIEW_MS)
        self._ghost_timer.timeout.connect(self.update_preview)

        self._follow_timer = QtCore.QTimer()
        self._follow_timer.setSingleShot(True)
        self._follow_timer.setInterval(0)
        self._follow_timer.timeout.connect(self.follow_drag)
        self._ghost_frame = None
        self.follow_ms = None
        self._source = GeometrySource(self.doc, self.ghost, self.schedule_preview)
        self.column_work = ColumnWork(self)
        self._ok_follows = None
        self._cut_list_token = None
        self._cut_list_input = None
        self.profile = profiles_field(self)
        form.addRow("Profiles", self.profile)
        self.start = segmented(START_BUTTONS)
        form.addRow("Start", self.start)
        self.start_offset = quantity_box("mm", 0.0)
        form.addRow("Start Offset", self.start_offset)
        self.direction = segmented(DIRECTION_BUTTONS)
        form.addRow("Direction", self.direction)
        self.measurement = segmented(MEASUREMENT_BUTTONS)
        form.addRow("Measurement", self.measurement)
        self.extent = segmented(EXTENT_BUTTONS)
        form.addRow("Extent Type", self.extent)
        self.distance = quantity_box("mm", 10.0)
        form.addRow("Distance", self.distance)
        self.distance2 = quantity_box("mm", 10.0)
        form.addRow("Distance (side 2)", self.distance2)

        self.flip = QtWidgets.QCheckBox("Flip")
        self.flip.setToolTip("Flip: the extrude runs to the other side of the profile")
        form.addRow(self.flip)

        self.to_object = self.picker("Object", kinds=("Face", ""), required=False)
        form.addRow("Object", self.to_object)
        self.to_offset = quantity_box("mm", 0.0)
        form.addRow("Offset", self.to_offset)

        self.to_note = QtWidgets.QLabel("")
        self.to_note.setWordWrap(True)
        self.to_note.setVisible(False)
        form.addRow(self.to_note)
        self.operation = icon_combo([(label, "") for label, _ in OPERATION_ROWS])
        for index, (_, name) in enumerate(OPERATION_ROWS):
            set_item_icon(self.operation, index, name)
        form.addRow("Operation", self.operation)
        self.cut_list = QtWidgets.QListWidget()

        adaptive.cap_height(self.cut_list, adaptive.px(110))
        form.addRow("Objects To Cut", self.cut_list)

        self.join_list = QtWidgets.QListWidget()
        adaptive.cap_height(self.join_list, adaptive.px(110))
        form.addRow("Objects To Join", self.join_list)
        self._join_token = None
        self._join_bodies = {}

        self.join_list.itemChanged.connect(self._join_ticked)

        self.scale_note = QtWidgets.QLabel("")
        self.scale_note.setWordWrap(True)
        self.scale_note.setVisible(False)
        form.addRow(self.scale_note)
        self._scale_timer = QtCore.QTimer()
        self._scale_timer.setSingleShot(True)
        self._scale_timer.setInterval(150)
        self._scale_timer.timeout.connect(self._scale_note_later)

        self.cut_list.itemChanged.connect(self.schedule_scale_note)

        self.shape_settings = Section("Shape Settings")
        self.taper = quantity_box("deg", 0.0, -89, 89)
        self.shape_settings.add_row("Taper Angle", self.taper)
        formula_box.keep(self.distance, self.distance2, self.taper)
        form.addRow(self.shape_settings)
        self.direction.changed.connect(self.refresh_visibility)
        self.extent.changed.connect(self.refresh_visibility)
        self.start.changed.connect(self.refresh_visibility)
        self.operation.currentIndexChanged.connect(self._operation_taken_by_hand)
        self.operation.activated.connect(self._operation_taken_by_hand)
        self.operation.currentIndexChanged.connect(self.refresh_visibility)
        self.connect_reach_inputs()
        self.refresh_visibility()

    operation_taken = False
    _told_way = (None, False)

    def _operation_taken_by_hand(self, *_index):
        self.operation_taken = True

    def _follow_direction(self, result):
        op = self._operation()
        if self.operation_taken or op not in ("join", "cut") or self._direction() != "one" or result["frame"] is None:
            return False
        _point, forward, _ahead, behind = result["frame"]
        asked = (picked_inputs(self.profile), tuple(round(v, 6) for v in forward), round(behind or 0.0, 6))
        if self._told_way[0] != asked:
            obj, subs = extrude._profile_parts(self._profile_arg())
            with extrude.hit_memo(self._hit_store(), stable=True):
                target = self._join_target_now(obj, subs, result["frame"], obj.Document)
                self._told_way = asked, target is not None and extrude.into_material(self._profile_arg(), target, result["frame"])
        goes = "cut" if self._told_way[1] else "join"
        if goes == op:
            return False
        self.operation.setCurrentIndex(OPERATION_CODES.index(goes))
        self.operation_taken = False
        return True

    def connect_reach_inputs(self):
        for w in (self.distance, self.distance2, self.start_offset, self.taper):
            try:
                w.valueChanged.connect(self.reach_changed)
            except Exception:
                pass
        self.measurement.changed.connect(self.reach_changed)
        self.flip.toggled.connect(self.reach_changed)

    def reach_changed(self, *args):
        if self.operation.currentIndex() in (OPERATION_CUT, OPERATION_INTERSECT):
            self.fill_cut_list()

        self.refresh_ok()

        self.gpu_follow()
        self.schedule_preview()

    def schedule_preview(self):
        if self._finished or self._applying:
            return
        handle = getattr(self, "handle", None)

        held = handle is not None and getattr(handle, "dragging", False)
        try:
            self._ghost_timer.start(DRAG_PAUSE_MS if held else PREVIEW_MS)
        except Exception:
            self.update_preview()

    def selection_changed(self):
        self.fill_cut_list()
        self.schedule_preview()

    def field_emptied(self, field):
        if getattr(self, "_ghost_timer", None) is None:
            return
        if field is getattr(self, "profile", None) and not self._finished and not self._applying:
            self._ghost_timer.stop()
            self.gpu_clear()
            self.ghost.clear()
            self.handle_hide()

    def cleanup(self):
        for timer in ("_ghost_timer", "_follow_timer"):
            try:
                getattr(self, timer).stop()
            except Exception:
                pass
        try:
            self._scale_timer.stop()
        except Exception:
            pass
        super().cleanup()
        self.column_work.forget()
        self.handle_close()
        self.see.clear()
        self._source.close()
        self.gpu_end()
        if getattr(self, "_gpu_handed", None) is None:
            self.ghost.clear()

    def update_preview(self):
        self._ghost_timer.stop()
        if self._finished or self._applying:
            self.gpu_clear()
            self.ghost.clear()
            self.handle_hide()
            return
        if not self.profile.items or (self._extent() == "to_object" and not self.to_object.items):
            self.gpu_clear()
            self.ghost.clear()
            self.handle_hide()
            return
        op = self._operation()
        try:
            prepared = self._prepared()
            if prepared is None:
                self.ghost.clear()
                self.handle_hide()
                return
            token, result = prepared
            if result["frame"] is None and result["waiting"]:
                self.refresh_ok()
                self.gpu_clear()
                self.ghost.clear()
                self.handle_hide()
                return
            if self._follow_direction(result):
                return
            if op in ("cut", "intersect"):
                self.fill_cut_list(prepared)
                self._ticks_drawn = self._ticked_keys()
                self.warm_again()
            elif op == "join":
                self.fill_join_list(prepared)
            self.refresh_ok()
            if result["preview_error"] is not None:
                raise result["preview_error"].with_traceback(None)
            shape = result["shape"]
        except Exception as exc:
            App.Console.PrintLog("[HD] preview skipped: %s\n" % exc)
            self.gpu_clear()
            self.ghost.clear()
            self.handle_hide()
            return

        held = self.handle_follow(result["arrow"], op)
        see = see_through.wanted(op)
        if see:
            self.gpu_clear()
            self.ghost.show(shape, operation=op, key=token, arrow=result["arrow"], arrow_head=not held, xray=True)
            self.see_follow(op, result)
        elif self.gpu_show(op, result):
            arrow = None if self._extent() == "all" else result["arrow"]
            self.ghost.show(shape, operation=op, key=token, arrow=arrow, faces=self.gpu.unresolved,
                            edges=False, overlay=self.gpu.node(), arrow_head=not held)
            self._gpu_ghost_args = (shape, op, token)
        else:
            self.ghost.show(shape, operation=op, key=token, arrow=result["arrow"], arrow_head=not held)
        if not see:
            self.see.clear()
        self._ghost_frame = result.get("frame") if self.ghost.root is not None else None
        if self.ghost.root is None:
            self.handle_hide()
            self.see.clear()

    def see_follow(self, op, result):
        try:
            if self.ghost.root is None:
                self.see.clear()
                return 0
            cut, _rows = self.gpu_targets(result)
            reach = result.get("reachable") or set()
            bodies, keys = [], set()
            for name, t in cut:
                if name not in reach:
                    continue
                b = placed.body_of(t)
                key = (b.Document.Name, b.Name)
                if key not in keys:
                    keys.add(key)
                    bodies.append(b)
            return self.see.show(self.ghost.target_view(), bodies)
        except Exception as exc:
            App.Console.PrintLog("[HD] see-through preview not drawn: %s\n" % exc)
            self.see.clear()
            return 0

    def handle_kind(self):
        if self._extent() != "distance":
            return None
        direction = self._direction()
        if direction == "one":
            return 1.0
        if direction == "symmetric":
            return 1.0 if self._measurement() == "half" else 2.0
        return None

    def handle_follow(self, arrow, op):
        try:
            if arrow is None or self.handle_kind() is None or abs(self.distance.hd_value()) <= extrude.TOL:
                self.handle_hide()
                return False
            if getattr(self, "handle", None) is None:
                from hybriddesign.gui import extrude_handle
                self.handle = extrude_handle.DistanceHandle(self.distance.hd_value, self.handle_dragged,
                                                            on_set=self.handle_typed, label="Distance")
            view = self.ghost.target_view()
            frame = self.view_frame(view) if view is not None else None
            placed = self.handle.place(view, arrow[0], arrow[1], arrow[2],
                                       preview.COLORS.get(op, preview.COLORS["neutral"]), frame=frame)
            return bool(placed or self.handle.dragging)
        except Exception as exc:
            App.Console.PrintLog("[HD] the extrude handle was not placed: %s\n" % exc)
            return False

    def handle_hide(self):
        handle = getattr(self, "handle", None)
        if handle is not None:
            handle.clear()

    def handle_dragged(self, start_length, length, start_distance):
        if self._finished or self._applying:
            return
        factor = self.handle_kind()
        if factor is None:
            return
        sign = -1.0 if start_distance < 0 else 1.0
        value = abs(start_distance) + factor * (length - start_length)
        if self._direction() == "symmetric":
            value = max(value, 0.0)
        self.distance.hd_set(round(sign * value, 3))
        try:
            self._follow_timer.start()
        except (AttributeError, RuntimeError):
            pass

    def follow_drag(self):
        handle = getattr(self, "handle", None)
        if self._finished or self._applying or handle is None or not handle.dragging:
            return False
        frame0 = self._ghost_frame
        if frame0 is None or self._extent() != "distance":
            return False
        if getattr(self, "gpu", None) is not None and getattr(self.gpu, "active", False):
            return False
        started = time.perf_counter()
        try:
            args = dict(self._sweep_args(), bodies=None)
            frame1 = extrude.sweep(self._profile_arg(), self.distance.hd_value(), **args)
            rows = stretch_rows(frame0, frame1)
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude ghost did not follow the drag: %s\n" % exc)
            return False
        if rows is None or not self.ghost.stretch(rows):
            return False
        ms = (time.perf_counter() - started) * 1000.0
        self.follow_ms = ms
        try:
            from hybriddesign.gui import responsiveness as rs
            rs.record(self.response_tool(), "follow", ms)
        except Exception:
            pass
        return True

    def handle_typed(self, value):
        if self._finished or self._applying:
            return
        self.distance.hd_set(round(float(value), 3))

    def handle_close(self):
        handle = getattr(self, "handle", None)
        if handle is not None:
            try:
                handle.close()
            except Exception as exc:
                App.Console.PrintLog("[HD] the extrude handle was not closed: %s\n" % exc)

    def handle_under(self, view, x, y):
        handle = getattr(self, "handle", None)
        return handle is not None and handle.under(view, x, y)

    def prefill(self, picks):
        if self.ctx.get("sketch") is not None:
            sk = self.ctx["sketch"]
            self.profile.set_picks([selection.Pick(sk, sk, "", "")])
        else:
            self.profile.set_picks([p for p in picks if p.owner.TypeId == SKETCH_TYPE
                                    or p.element.startswith(("Face", "Wire"))])
        if not self.profile.items or self._needs_regions() or self._more_to_pick():
            self.set_active_field(self.profile)
        self.fill_cut_list()
        self.schedule_preview()
        self.start_warm_up()

    WARM_BUDGET_S = 0.04

    def start_warm_up(self):
        try:
            others = [d for d in (self.view_doc or self.doc).getDependentDocuments(False)
                      if d is not (self.view_doc or self.doc)]
        except Exception:
            others = []
        if not others or not self.profile.items:
            return
        self._warm_enabled = True
        self._warm_queue = None
        self._warm_rough = None
        self._warming = False
        QtCore.QTimer.singleShot(0, self._warm_step)

    def _warm_step(self):
        if self._finished or self._applying or getattr(self, "_warming", False):
            return
        from hybriddesign import kernel_gate
        if kernel_gate.busy() or getattr(getattr(self, "handle", None), "dragging", False):
            QtCore.QTimer.singleShot(200, self._warm_step)
            return
        self._warming = True
        try:
            more = self._warm_slice()
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude warm-up stopped: %s\n" % exc)
            more = False
        finally:
            self._warming = False
        if more:
            QtCore.QTimer.singleShot(0, self._warm_step)

    def _warm_slice(self):
        obj, subs = extrude._profile_parts(self._profile_arg())
        if extrude.profile_problem(obj, subs):
            return False
        t0 = time.perf_counter()
        revision = getattr(self._source, "_revision", None)
        if getattr(self, "_warm_revision", None) != revision:
            self._warm_revision = revision
            self._warm_queue = None
            self._warm_rough = None
        with extrude.hit_memo(self._hit_store(), stable=True):
            if self._warm_queue is None and self._warm_rough is None:
                queue = [t for t, _text in self.cut_candidates()]
                self._warm_all = list(queue)
                self._warm_rough = (queue, [])
                return True
            if self._warm_rough is not None:
                pending, near = self._warm_rough
                column = extrude._column(obj, subs)
                if column is None:
                    near.extend(pending)
                    del pending[:]
                while pending and time.perf_counter() - t0 < self.WARM_BUDGET_S:
                    t = pending.pop(0)
                    try:
                        missed = column.missed(t)
                    except Exception:
                        missed = False
                    if not missed:
                        near.append(t)
                if pending:
                    return True
                self._warm_rough = None
                self._warm_queue = near
                self._warm_near = bool(near)
                return True
            if getattr(self, "_warm_near", False) and not getattr(self, "_warm_boxed", None) == self._warm_revision:
                boxing = getattr(self, "_warm_boxing", None)
                if boxing is None or boxing[0] != self._warm_revision:
                    boxing = self._warm_boxing = (self._warm_revision,
                                                  extrude.bodies_box_steps(list(getattr(self, "_warm_all", []))))
                while time.perf_counter() - t0 < self.WARM_BUDGET_S:
                    try:
                        next(boxing[1])
                    except StopIteration:
                        self._warm_boxed = self._warm_revision
                        self._warm_boxing = None
                        break
                return True
            column = extrude._column(obj, subs)
            if column is None:
                return False
            if self.column_work.heavy(column, self._warm_queue):
                self._look_ahead(column)
                self._warm_queue = []
            while self._warm_queue and time.perf_counter() - t0 < self.WARM_BUDGET_S:
                column.of([self._warm_queue.pop(0)])
            if self._warm_queue:
                return True
            if self._warm_crossed(column, t0):
                return True
        return self._warm_shared(t0)

    def _look_ahead(self, column):
        reach = max(abs(self.distance.hd_value()), 1.0)
        near = []
        for t in column.unasked(getattr(self, "_warm_all", None) or []):
            if column.away(t) <= reach:
                near.append((column.away(t, exact=True), len(near), t))
        self.column_work.ahead(column, [row[-1] for row in sorted(near) if row[0] <= reach])

    def _warm_crossed(self, column, t0):
        if not self.gpu_wanted("cut"):
            return False
        state = getattr(self, "_warm_cross", None)
        if state is None or state[0] != self._warm_revision:
            state = self._warm_cross = (self._warm_revision, column.crossed(getattr(self, "_warm_all", [])), set())
        _revision, pending, seen = state
        if not pending:
            return False
        while pending and time.perf_counter() - t0 < self.WARM_BUDGET_S:
            t = pending.pop(0)
            try:
                body = placed.body_of(t)
                key = (body.Document.Name, body.Name)
                if key not in seen:
                    seen.add(key)
                    gpu_csg.body_mesh(body)
            except Exception as exc:
                App.Console.PrintLog("[HD] extrude warm-up of %s: %s\n" % (getattr(t, "Label", "?"), exc))
        return True

    def _warm_shared(self, t0):
        if self._operation() not in ("cut", "intersect") or self._cut_list_token is None or self.column_work.waiting():
            return False
        key = self._sweep_key()
        state = getattr(self, "_warm_shared_state", None)
        if state is None or state[0] != key:
            keys = [self.cut_list.item(i).data(QtCore.Qt.UserRole) for i in self.reachable_rows()]
            if not keys:
                self._warm_shared_state = (key, None, True)
                return False
            self._warm_shared_state = (key, self._shared_steps(keys, analyse=False), False)
            return True
        key, steps, walked = state
        if steps is None:
            return False
        if not walked:
            self._places()
            self._warm_shared_state = (key, steps, True)
            return True
        while time.perf_counter() - t0 < self.WARM_BUDGET_S:
            try:
                next(steps)
            except StopIteration:
                self._warm_shared_state = (key, None, True)
                self.schedule_scale_note()
                return False
        return True

    def warm_again(self):
        if self._finished or self._applying or getattr(self, "_warm_kicked", False):
            return
        if not getattr(self, "_warm_enabled", False):
            return
        self._warm_kicked = True

        def kick():
            self._warm_kicked = False
            self._warm_step()
        QtCore.QTimer.singleShot(0, kick)

    def _more_to_pick(self):
        owner = self.profile.items[0].owner
        return owner.TypeId == SKETCH_TYPE and (bool(self.profile.region_picks()) or len(owner.Shape.Wires) > 1)

    def _needs_regions(self):
        try:
            obj, subs = extrude._profile_parts(self._profile_arg())
            problem = extrude.profile_problem(obj, subs)
            return bool(problem) and problem[1] == extrude.REGIONS_HINT
        except Exception:
            return False

    def refresh_visibility(self, *args):
        d = self.direction.currentIndex()
        e = self.extent.currentIndex()
        op = self.operation.currentIndex()
        self.layout.labelForField(self.start_offset).setVisible(self.start.currentIndex() == START_OFFSET)
        self.start_offset.setVisible(self.start.currentIndex() == START_OFFSET)
        self.layout.labelForField(self.measurement).setVisible(d == 2)
        self.measurement.setVisible(d == 2)
        self.layout.labelForField(self.distance2).setVisible(d == 1 and e == 0)
        self.distance2.setVisible(d == 1 and e == 0)
        self.layout.labelForField(self.distance).setVisible(e == 0)
        self.distance.setVisible(e == 0)
        for w in (self.to_object, self.to_offset):
            self.layout.labelForField(w).setVisible(e == 1)
            w.setVisible(e == 1)
        self.update_to_note()

        self.flip.setVisible(d != 2 and e != 1)

        shown_before = getattr(self, "_extent_shown", 0)
        self._extent_shown = e
        if e == 1 and shown_before != 1 and not self.to_object.items and self.active_field is not self.to_object:
            self.set_active_field(self.to_object)
        elif e != 1 and shown_before == 1 and self.active_field is self.to_object:
            self.set_active_field(None if self.profile.items else self.profile)
        listed = op in (OPERATION_CUT, OPERATION_INTERSECT)
        self.layout.labelForField(self.cut_list).setVisible(listed)
        self.cut_list.setVisible(listed)
        joined = op == OPERATION_JOIN
        self.layout.labelForField(self.join_list).setVisible(joined)
        self.join_list.setVisible(joined)

        self.extent.buttons[EXTENT_ALL].setEnabled(True)
        if listed:
            self.fill_cut_list()
        if joined:
            self.fill_join_list()
        if not listed and not joined:
            self.show_scale_note("")
        self.refresh_ok()
        self.schedule_preview()

    def _profile_owners(self):
        return profile_owners(self.profile)

    def static_to_object(self):
        first = self.to_object.first
        return first if isinstance(first, StaticFacePick) else None

    def update_to_note(self):
        pick = self.static_to_object() if self._extent() == "to_object" else None
        try:
            if pick is None:
                self.to_note.setText("")
                self.to_note.setVisible(False)
                return
            here = pick.owner.Document is self.doc
            part = (context.body_of(pick.owner) or pick.owner).Label if here else pick.owner.Document.Label
            self.to_note.setText("%s of %s is %s: the extrude goes to where it is now, a fixed depth "
                                 "that won't follow %s" % (pick.element, part, "seen beside a copy" if here
                                                           else "in another file", part))
            self.to_note.setVisible(True)
        except RuntimeError:
            pass

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if (self.active_field is self.to_object and not self._finished and not self._applying
                and (self.foreign_file_pick(doc_name, obj_name, sub_name) or self._seen_apart())
                and self.take_foreign_face()):
            return
        return super().addSelection(doc_name, obj_name, sub_name, pnt)

    def _seen_apart(self):
        view = self.view_doc or self.doc
        try:
            last = selection.picks(view)[-1:]
            ours = [p for p in self.profile.items if getattr(p, "root", None) is not None]
        except Exception:
            return False
        return bool(last) and linked.stands_apart(last[0], ours, self.doc, view)

    def take_foreign_face(self):
        view = self.view_doc or self.doc
        try:
            ours = [p for p in self.profile.items if getattr(p, "root", None) is not None]
            picks = [p for p in selection.picks(view) if str(p.element).startswith("Face")
                     and ((p.owner.Document is not self.doc and p.owner.Document is not view)
                          or linked.stands_apart(p, ours, self.doc, view))]
            if not picks:
                return False
            pick = picks[-1]
            shown = pick.root.getSubObject(pick.path, retType=0)
            frame = linked.doc_frame(self.doc, view, ours)
            if shown is None or shown.isNull() or frame is None:
                return False
            face = shown.copy()
            face.Placement = frame.inverse().multiply(face.Placement)
        except Exception as exc:
            App.Console.PrintLog("[HD] a face of another file not taken for To Object: %s\n" % exc)
            return False
        self.to_object.items = [StaticFacePick(pick, face)]
        self.to_object.refresh()
        self.update_to_note()
        self.selection_changed()
        QtCore.QTimer.singleShot(0, self.advance_field)
        return True

    def _profile_arg(self):
        return profile_argument(self.profile)

    def cut_reach(self):
        return extrude._cut_reach(self.distance.hd_value(), self.distance2.hd_value(),
                                  self._direction(), self._extent(), self._measurement())

    def _measurement(self):
        return "half" if self.measurement.currentIndex() == 0 else "whole"

    def _start_offset(self):
        return self.start_offset.hd_value() if self.start.currentIndex() == START_OFFSET else 0.0

    def _sweep_args(self):
        return dict(direction=self._direction(), distance2=self.distance2.hd_value(), extent=self._extent(),
                    to_object=self.to_object.first.ref if self.to_object.first else None,
                    to_offset=self.to_offset.hd_value(), flip=self.flip.isChecked(),
                    measurement=self._measurement(), operation=self._operation(), bodies=None,
                    start_offset=self._start_offset())

    def sweep_frame(self):
        prepared = self._prepared()
        if prepared is None:
            raise HDError("The preview inputs changed; try again")
        result = prepared[1]
        if result["frame_error"] is not None:
            raise result["frame_error"].with_traceback(None)
        if result["frame"] is None:
            raise HDError(self.column_work.text())
        return result["frame"]

    def _prepared(self):
        profile = self._profile_arg()
        args = self._sweep_args()
        distance = self.distance.hd_value()
        key = self._input_key(args)

        def build():
            with extrude.hit_memo(self._hit_store(), stable=True):
                return _build()

        def _build():
            needs = args["operation"] in ("cut", "intersect") or args["extent"] == "all"
            candidates = self.cut_candidates() if needs else []
            bodies = [t for t, _text in candidates] if needs else None
            sweep_args = dict(args, bodies=bodies)
            obj, subs = extrude._profile_parts(profile)
            frame = frame_error = preview_error = shape = arrow = None
            reachable, waiting = set(), []
            column = extrude._column(obj, subs) if needs else None
            if column is not None:
                column.allow = self.column_work.allow(column)
            try:
                try:
                    frame = extrude.sweep(profile, distance, **sweep_args)
                except extrude.StillLooking as exc:
                    waiting = exc.bodies
                except Exception as exc:
                    frame_error = preview_error = exc.with_traceback(None)
                if frame is not None and args["operation"] in ("cut", "intersect"):
                    try:
                        hit = extrude.bodies_hit(obj, subs, candidates=bodies, span=frame[1:])
                    except extrude.StillLooking as exc:
                        waiting, hit = exc.bodies, exc.found
                    except Exception:
                        hit = []
                    reachable = {target_key(b) for b in hit}
                    if column is not None and not waiting:
                        rest = column.unasked(bodies)
                        if len(rest) <= column.allow:
                            column.of(rest)
            finally:
                if column is not None:
                    column.allow = None
            if frame is not None:
                try:
                    shape = extrude.preview_shape(profile, distance, frame=frame, **sweep_args)
                    point, forward = extrude.preview_direction(profile, distance=distance, frame=frame, **sweep_args)

                    point = extrude.arrow_base(point, forward, shape)
                    reach = [(App.Vector(v.Point) - point).dot(forward) for v in shape.Vertexes] if shape is not None else []
                    arrow = point, forward, max(max(reach, default=0.0), 0.0)
                except Exception as exc:
                    preview_error = exc.with_traceback(None)
            return dict(input_key=key, bodies=bodies or [], frame=frame, frame_error=frame_error, shape=shape,
                        arrow=arrow, preview_error=preview_error, reachable=reachable, column=column, waiting=waiting,
                        candidates=candidates)

        for _turn in (1, 2):
            prepared = self._source.get((key, self.column_work.round), build)
            if prepared is None or prepared[1]["column"] is None:
                break
            with extrude.hit_memo(self._hit_store(), stable=True):
                if self.column_work.look(prepared[1]["column"], prepared[1]["waiting"]):
                    break
        return prepared

    def _input_key(self, args=None):
        args = args if args is not None else self._sweep_args()
        return (picked_inputs(self.profile), picked_inputs(self.to_object), self.distance.hd_value(),
                tuple((k, v) for k, v in args.items() if k not in ("to_object", "bodies")))

    def crossed_rows(self, result):
        column = result.get("column")
        if column is None:
            return set(result["reachable"])
        with extrude.hit_memo(self._hit_store(), stable=True):
            return set(result["reachable"]) | {target_key(b) for b in column.crossed(result["bodies"])}

    def column_answered(self):
        if self._finished or self._applying:
            return
        self.update_preview()
        kept = self._ok_follows
        missing = self.refresh_ok()
        if kept is None or self.column_work.waiting():
            return
        self._ok_follows = None
        if kept == self._input_key() and not missing:
            QtCore.QTimer.singleShot(0, self.accept)

    def column_goes_on(self):
        if not self._finished and not self._applying:
            self.refresh_ok()

    def ok_waits(self):
        return bool(self._waits) and self.column_work.waiting()

    _waits = False

    def accept(self):
        if not self._finished and not self._applying and not self.operation_taken and self._ghost_timer.isActive():
            self.update_preview()
        if not self._finished and not self._applying and self.ok_waits():
            self._ok_follows = self._input_key()
            self.refresh_ok()
            return False
        self._ok_follows = None
        return super().accept()

    def _hit_store(self):
        revision = getattr(self._source, "_revision", None)
        if getattr(self, "_store_revision", object()) != revision:
            self._store_revision = revision
            self._store = {}
        return self._store

    def cut_candidates(self):
        key = (getattr(self._source, "_revision", None), self._operation(), picked_inputs(self.profile))
        cached = getattr(self, "_candidates_cache", None)
        if cached is not None and cached[0] == key:
            return list(cached[1])
        candidates = self._cut_candidates_now()

        if self._targets[0] != key[0]:
            self._targets = (key[0], {})
        same = self._targets[1]
        candidates = [(same.setdefault((type(t), target_key(t)), t), text) for t, text in candidates]
        self._candidates_cache = (key, list(candidates))
        return candidates

    _targets = (None, {})

    def _cut_candidates_now(self):
        picks = [p for p in (self.profile.items or []) if getattr(p, "root", None) is not None]
        try:
            picks += [p for p in selection.picks(self.view_doc or self.doc)]
        except Exception:
            pass

        return cut_candidates(self.doc, self.view_doc or self.doc, picks, plain=self._operation() == "cut")

    def fill_cut_list(self, prepared=None, refresh=True):
        if not self.profile.items or self._operation() not in ("cut", "intersect"):
            self.cut_list.clear()
            self._cut_list_token = None
            self._cut_list_input = None
            if refresh:
                self.refresh_ok()
            return
        try:
            prepared = prepared if prepared is not None else self._prepared()
            if prepared is None:
                return
            token, result = prepared
            if token is self._cut_list_token:
                return
            input_key = result["input_key"]
            candidates = result.get("candidates") or [(b, b.Label) for b in result["bodies"]]
        except Exception:
            token, result, input_key = None, None, None
            candidates = self.cut_candidates()

        checks = {}
        if input_key is not None and input_key == self._cut_list_input:
            for i in self.reachable_rows():
                item = self.cut_list.item(i)
                checks[item.data(QtCore.Qt.UserRole)] = item.checkState()
        self._cut_list_token = token
        self._cut_list_input = input_key

        one_sided = self._direction() == "one"
        self._cut_targets = {}
        with extrude.hit_memo(self._hit_store(), stable=True):
            rows = self._row_states(candidates, result, one_sided)
        self._show_rows(rows, checks)
        self.refresh_scale_note()

        if refresh:
            self.refresh_ok()

    SCALE_BUDGET_S = 0.04

    def show_scale_note(self, text):
        try:
            self.scale_note.setText(text)
            self.scale_note.setVisible(bool(text))
        except RuntimeError:
            pass

    _ticks_drawn = None

    def _ticked_keys(self):
        items = [self.cut_list.item(i) for i in self.reachable_rows()]
        return [item.data(QtCore.Qt.UserRole) for item in items if item.checkState() == QtCore.Qt.Checked]

    def _ticked_targets(self):
        targets = [getattr(self, "_cut_targets", {}).get(key) for key in self._ticked_keys()]
        return [t for t in targets if t is not None]

    def refresh_scale_note(self):
        operation = self._operation()
        if self._finished or self._applying or operation not in ("cut", "intersect"):
            return
        if self.column_work.waiting():
            self.show_scale_note("")
            return
        targets = self._ticked_targets()
        files = set(placed.body_of(t).Document.Name for t in targets)
        independent = self._known_independent()
        gone = self._known_gone(targets) if operation == "cut" else 0

        big = len(files) > 1 or bool(independent) or bool(gone)
        self.show_scale_note(extrude.scale_note(operation, len(targets), len(files), independent=independent,
                                                gone=gone) if big else "")

    def _known_independent(self):
        warm = getattr(self, "_warm_enabled", False)
        if not warm and not self._places():
            return 0
        state = getattr(self, "_warm_shared_state", None)
        if warm and (state is None or state[0] != self._sweep_key() or state[1] is not None):
            return None
        keys = self._ticked_keys()
        try:
            groups = [g for g in self._shared_steps(keys, analyse=False) if g is not None]
        except Exception as exc:
            App.Console.PrintLog("[HD] scale note: parts shown at several places not counted: %s\n" % exc)
            return None
        return sum(len(g.independent()) for g in groups)

    def _known_gone(self, targets):
        if abs(self.taper.hd_value()) > 1e-9 or not targets:
            return 0 if targets else None
        try:
            frame = self.sweep_frame()
            obj, subs = extrude._profile_parts(self._profile_arg())
        except Exception:
            return None
        key = (self._sweep_key(), tuple(target_key(t) for t in targets))
        state = getattr(self, "_gone_state", None)
        if state is None or state[0] != key:
            memo = getattr(self, "_gone_memo", None)
            if memo is None or memo[0] != getattr(self._source, "_revision", None):
                memo = self._gone_memo = (getattr(self._source, "_revision", None), {})
            state = self._gone_state = (key, list(targets), [0], memo[1])
        _key, pending, gone, volumes = state
        params = dict(forward=frame[1], ahead=frame[2], behind=frame[3], volume_memo=volumes)
        t0 = time.perf_counter()
        with extrude.hit_memo(self._hit_store(), stable=True):
            while pending and time.perf_counter() - t0 < self.SCALE_BUDGET_S:
                t = pending.pop(0)
                try:
                    if extrude.swallowed(obj, subs, t, params):
                        gone[0] += 1
                except Exception as exc:
                    App.Console.PrintLog("[HD] scale note: %s not measured: %s\n" % (getattr(t, "Label", "?"), exc))
        if pending:
            QtCore.QTimer.singleShot(0, self._scale_note_later)
            return None
        return gone[0]

    def schedule_scale_note(self, *args):
        try:
            self._scale_timer.start()
        except RuntimeError:
            pass

    def _scale_note_later(self):
        if self._finished or self._applying:
            return
        self.refresh_scale_note()
        if self._operation() in ("cut", "intersect") and self._ticked_keys() != self._ticks_drawn:
            self.refresh_ok()
            self.schedule_preview()

    def _join_body(self):
        body = self.ctx.get("body")
        if body is not None and not extrude._has_material(context.body_of(body) or body):
            return None
        return body

    def _join_target_now(self, obj, subs, frame, doc):
        return extrude.join_target(obj, subs, self._join_body(), frame, doc)

    def _swept(self, obj, subs, frame):
        return extrude._span_prism(obj, subs, frame[1], frame[2], frame[3])

    def _may_join(self, body):
        return True

    def fill_join_list(self, prepared=None):
        if not self.profile.items or self._operation() != "join":
            self.join_list.clear()
            self._join_token = None
            self._join_bodies = {}
            self.show_scale_note("")
            return
        try:
            prepared = prepared if prepared is not None else self._prepared()
            if prepared is None:
                return
            token, result = prepared
            if token is self._join_token:
                return
            frame = result["frame"]
            if frame is None:
                raise HDError("no sweep")
            obj, subs = extrude._profile_parts(self._profile_arg())
            doc = obj.Document
            with extrude.hit_memo(self._hit_store(), stable=True):
                target = self._join_target_now(obj, subs, frame, doc)
            if target is None:
                rows, mates = [], []
            else:
                home, here = context.component_of(target), bodies_here(self)
                others = [b for b in extrude._target_bodies(target.Document)
                          if b is not target and b.Name in here and context.component_of(b) is home
                          and extrude._has_material(b) and self._may_join(b)]
                mates = extrude.join_participants(self._swept(obj, subs, frame), target, others)
                rows = [(b, any(b is m for m in mates)) for b in mates + [b for b in others
                                                                           if all(b is not m for m in mates)]]
        except Exception as exc:
            App.Console.PrintLog("[HD] Objects To Join not listed: %s\n" % exc)
            self.join_list.clear()
            self._join_token = None
            self._join_bodies = {}
            self.show_scale_note("")
            return
        self._join_token = token
        self._join_bodies = dict((b.Name, b) for b, _can in rows)
        self._join_target = target
        blocked = self.join_list.blockSignals(True)
        self.join_list.clear()
        for b, can in rows:
            item = QtWidgets.QListWidgetItem(b.Label if can else "%s  (the extrude does not meet it)" % b.Label)
            flags = item.flags() | QtCore.Qt.ItemIsUserCheckable
            if not can:
                flags &= ~QtCore.Qt.ItemIsEnabled
            item.setFlags(flags)
            item.setCheckState(QtCore.Qt.Checked if can else QtCore.Qt.Unchecked)
            item.setData(QtCore.Qt.UserRole, b.Name)
            self.join_list.addItem(item)
        self.join_list.blockSignals(blocked)
        self._join_ticked()

    def joined_bodies(self):
        if self._join_token is None:
            return None
        out = []
        for i in range(self.join_list.count()):
            item = self.join_list.item(i)
            if item.flags() & QtCore.Qt.ItemIsEnabled and item.checkState() == QtCore.Qt.Checked:
                b = self._join_bodies.get(item.data(QtCore.Qt.UserRole))
                if b is not None:
                    out.append(b)
        return out

    def before_copy(self):
        prepared = self._prepared() if self._operation() == "join" else None
        return prepared is not None and prepared[0] is self._join_token

    def after_copy(self, stood):
        prepared = self._prepared() if stood else None
        if prepared is not None:
            self._join_token = prepared[0]

    def _join_ticked(self, *args):
        bodies = self.joined_bodies() or []
        target = getattr(self, "_join_target", None)
        self.show_scale_note(extrude.scale_note("join", len(bodies), 1,
                                                target=getattr(target, "Label", None)) if bodies else "")

    def _places(self):
        picks = [p for p in (self.profile.items or []) if getattr(p, "root", None) is not None]
        token = (getattr(self._source, "_revision", None), picked_inputs(self.profile),
                 tuple((p.root.Document.Name, p.root.Name, getattr(p, "path", None)) for p in picks))
        cached = getattr(self, "_places_cache", None)
        if cached is not None and cached[0] == token:
            return cached[1]
        places = all_places(self.doc, self.view_doc or self.doc, picks)
        self._places_cache = (token, places)
        return places

    def _tool(self):
        try:
            prepared = self._prepared()
            if prepared is None:
                return None
            frame = prepared[1]["frame"]
            if frame is None:
                return None
            obj, subs = extrude._profile_parts(self._profile_arg())
            return extrude._span_prism(obj, subs, frame[1], frame[2], frame[3])
        except Exception as exc:
            App.Console.PrintLog("[HD] the cut's tool for shared parts: %s\n" % exc)
            return None

    def shared_groups(self, keys=None):
        if self._operation() not in ("cut", "intersect"):
            return []
        if keys is None:
            keys = self._ticked_keys()
        t0 = time.perf_counter()
        groups = []
        for g in self._shared_steps(keys):
            if g is not None:
                groups.append(g)
        self._shared_ms = (time.perf_counter() - t0) * 1000.0
        return groups

    def _sweep_key(self):
        return (self._cut_list_token, getattr(self._source, "_revision", None), self.taper.hd_value())

    def _shared_clips(self):
        sweep_key = self._sweep_key()
        if getattr(self, "_clips", (None,))[0] != sweep_key:
            old_key, old = getattr(self, "_clips", (None, {}))
            fresh = {}
            if old_key is not None and old_key[1] == sweep_key[1]:
                fresh.update((k, v) for k, v in old.items() if isinstance(k, tuple) and k and k[0] == "box")
            self._clips = (sweep_key, fresh)
        return self._clips[1]

    def _shared_inputs(self):
        places = self._places()
        tool = self._tool() if any(len(v) > 1 for v in places.values()) else None
        return places, tool, self.taper.hd_value(), self._shared_clips()

    def _shared_steps(self, keys, analyse=True, frozen=None):
        if frozen is not None:
            places, frozen_tool, taper, clips = frozen
        else:
            places, frozen_tool, taper, clips = self._places(), None, None, None
        if analyse:
            self._decided_places = places
        if not places:
            return
        keys = set(keys)
        tool = frozen_tool
        counts = {}
        if clips is None:
            clips = self._shared_clips()
        if taper is None:
            taper = self.taper.hd_value()
        for body_key, body_places in places.items():
            hits = [p for p in body_places if target_key(p.target) in keys]
            if not hits:
                continue
            away = places.unshown.count(placed.body_of(body_places[0].target))
            if len(body_places) < 2 and not away:
                continue
            for p in body_places:
                p.hit = p in hits
                p.key = target_key(p.target)
            if tool is None and frozen is None:
                tool = self._tool()
            g = yield from shared_cut.decide_steps(placed.body_of(body_places[0].target), body_places, tool,
                                                   taper=taper, clips=clips, elsewhere=away)
            g.key = body_key
            g.label = g.body.Label
            g.refusal = None
            if analyse and g.kind == shared_cut.SPLIT:
                from hybriddesign.gui import independent
                for place_set in g.independent():
                    for p in place_set:
                        try:
                            independent.analyse(*p.occurrence, cache=counts)
                        except HDError as exc:
                            g.refusal = exc.message
                        except Exception as exc:
                            g.refusal = str(exc)
                if g.refusal:
                    g.kind = shared_cut.KEEP
            yield g

    def _carry_out_shared(self, targets, keys, groups=None, store=None, before=None):
        self._shared_report = {"copies": [], "kept": []}
        self._carried_place = None
        if groups is None:
            self._places_cache = None
            groups = self.shared_groups(keys)
        if not groups:
            return targets
        self._shared_report["kept"] = [(g.label, g.refusal) for g in groups if g.refusal]
        from hybriddesign.gui import independent
        tx = self.ctx.get("tx")
        view = self.view_doc or self.doc

        inside = [g for g in groups if g.kind == shared_cut.SPLIT and g.key[0] == view.Name]
        if inside:
            groups = [g for g in groups if g not in inside]
            targets = yield from self._split_own_file(inside, targets, store)
            if not groups:
                return targets
        drop = set()
        moves = []
        for g in groups:
            if g.kind == shared_cut.SAME:
                drop.update(p.key for p in g.hits[1:])
            elif g.kind == shared_cut.SPLIT:
                for n, place_set in enumerate(g.sets):
                    drop.update(p.key for p in [p for p in place_set if p.hit][1:])
                    if n:
                        moves.append((g, place_set))
        out = [t for t in targets if target_key(t) not in drop]
        carried = [g for g in groups if g.kind == shared_cut.SPLIT and g.carried is not None]
        own = {}
        if carried:
            own = dict((target_key(p.target), p.occurrence) for v in (self._decided_places or {}).values() for p in v)
            copied = set(p.key for _g, place_set in moves for p in place_set)
            self._carried_place = self._place_to_carry([t for t in targets if target_key(t) not in copied], own)
            if self._carried_place is None:
                moves += [(g, [g.carried]) for g in carried]
        moved = set()
        made = set()
        for done, (g, place_set) in enumerate(moves, 1):
            self.show_progress("Making %s independent (%d of %d)" % (g.label, done, len(moves)))
            plans = []
            for p in place_set:
                root, path = p.occurrence
                try:
                    now = root.getSubObject(path, retType=1).getLinkedObject(True)
                except Exception:
                    now = None
                if now is not None and now.Document.Name in made:
                    continue
                plan = independent.analyse(*p.occurrence, allow_independent=True)
                if plan is None:
                    continue
                key = (plan.link.Document.Name, plan.link.Name)
                if key in moved:
                    continue
                moved.add(key)
                plans.append(plan)
            if not plans:
                continue
            copies = independent.make_group(plans, tx)
            yield ("copied", g.label)
            made.update(d.Name for d in copies.values())
            self._shared_report["copies"].extend(d.Label for d in copies.values())
            if tx is not None:
                for d in copies.values():
                    tx.include(d)
        if not moves:
            return out

        fresh = []
        for t in out:
            occurrence = getattr(t, "occurrence", None) if placed.is_placed(t) else None
            if occurrence is None and own.get(target_key(t)) is not None:
                root, path = own[target_key(t)]
                shown = root.getSubObject(path, retType=1).getLinkedObject(True)
                if shown.Document is not t.Document:
                    fresh.append(placed.Placed(shown, App.Placement(), t.Label, occurrence=(root, path)))
                    continue
            if occurrence is None:
                fresh.append(t)
                continue
            root, path = occurrence
            try:
                shown = root.getSubObject(path, retType=1).getLinkedObject(True)
            except Exception:
                shown = None
            if shown is None or shown is t.body or not context.is_body(shown):
                fresh.append(t)
            else:
                fresh.append(placed.Placed(shown, t.frame, t.where, occurrence=occurrence))

        old_by_occurrence = {}
        for t in (before or {}).values():
            occ = getattr(t, "occurrence", None) if placed.is_placed(t) else None
            if occ is not None:
                old_by_occurrence[(occ[0].Name, occ[1])] = t
        pairs = []
        for t in fresh:
            occ = getattr(t, "occurrence", None) if placed.is_placed(t) else None
            old = old_by_occurrence.get((occ[0].Name, occ[1])) if occ is not None else None
            if old is not None and old is not t:
                pairs.append((old, t))
        if pairs:
            extrude.alias_targets(store, pairs)
        self._shared_pairs = pairs
        return (yield from self._split_inside_files(groups, fresh, made))

    def _split_own_file(self, groups, targets, store):
        from hybriddesign.gui import independent
        tx = self.ctx.get("tx")
        view = self.view_doc or self.doc
        if tx is not None and view is not tx.doc:
            tx.include(view)
        self.show_progress("Making %s independent" % ", ".join(g.label for g in groups))
        links = {}
        for g in groups:
            for p in g.places:
                links[p] = None if p.fixed else independent.analyse(*p.occurrence).link
        moved = independent.split_own_file([[p.occurrence for p in place_set] for g in groups
                                            for place_set in g.independent()])
        yield ("copied", groups[0].label)
        out, pairs, keys = [], [], {}
        for g in groups:
            made = {}
            for p in g.hits:
                link = links[p]
                pair = moved.get((link.Document.Name, link.Name)) if link is not None else None
                body = pair.get(g.body.Name, g.body) if pair else g.body
                if body.Name in made:
                    continue
                if body is g.body:
                    made[body.Name] = p.target
                else:
                    made[body.Name] = placed.Placed(body, p.frame, getattr(p.target, "where", "") or g.label,
                                                    occurrence=p.occurrence)
                    pairs.append((p.target, made[body.Name]))
                    if self._shared_report is not None:
                        self._shared_report["copies"].append(body.Label)
            for p in g.hits:
                keys[p.key] = None
            first = next(p.key for p in g.hits)
            keys[first] = list(made.values())
        for t in targets:
            key = target_key(t)
            if key not in keys:
                out.append(t)
            elif keys[key] is not None:
                out += keys[key]
        if pairs:
            extrude.alias_targets(store, pairs)
            self._shared_pairs = pairs
        return out

    def _place_to_carry(self, targets, where):
        from hybriddesign.gui import occurrence_only
        tx = self.ctx.get("tx")
        if tx is None:
            return None
        found = None
        for t in targets:
            body = placed.body_of(t)
            if placed.is_plain(t) or body.Document is not tx.doc:
                continue
            occurrence = t.occurrence if placed.is_placed(t) else where.get(target_key(t))
            if occurrence is None:
                return None
            prefix = occurrence_only.entry_path(occurrence[0], occurrence[1], tx.doc)
            if prefix is None or (found is not None and (found[0] is not occurrence[0] or found[1] != prefix)):
                return None
            found = found or (occurrence[0], prefix, body)
        return found

    def _split_inside_files(self, groups, targets, made):
        from hybriddesign.gui import independent
        set_of = {}
        for g in groups:
            if g.kind != shared_cut.SPLIT:
                continue
            for n, place_set in enumerate(g.sets):
                for p in place_set:
                    if p.occurrence is not None:
                        set_of[(p.occurrence[0].Name, p.occurrence[1])] = (id(g), n)
        by_body = {}
        for i, t in enumerate(targets):
            occurrence = getattr(t, "occurrence", None) if placed.is_placed(t) else None
            ident = set_of.get((occurrence[0].Name, occurrence[1])) if occurrence is not None else None
            if ident is None:
                continue
            body = placed.body_of(t)
            by_body.setdefault((body.Document.Name, body.Name), []).append((ident, i))
        tx = self.ctx.get("tx")
        out = list(targets)
        for (doc_name, body_name), entries in by_body.items():
            sets = []
            for ident, i in entries:
                if ident not in sets:
                    sets.append(ident)
            if len(sets) < 2:
                continue
            body = App.getDocument(doc_name).getObject(body_name)
            if doc_name not in made and independent._occurrences(body.Document) > 1:
                App.Console.PrintWarning("[HD] %s: places inside %s share one body; they keep one part\n"
                                         % (body.Label, body.Document.Label))
                continue
            if tx is not None:
                tx.include(body.Document)
            for ident in sets[1:]:
                for _ident, i in [e for e in entries if e[0] == ident]:
                    t = out[i]
                    root, path = t.occurrence
                    chain = [o for o in root.getSubObjectList(path) if o is not None]
                    local = [o for o in chain if o.TypeId == "App::Link" and o.Document is body.Document]
                    if not local:
                        continue

                    part = independent.shown_part(local[-1], body)
                    copying = independent.copy_body_steps(local[-1], part)
                    next(copying)
                    yield ("body copy made", body.Label)
                    try:
                        next(copying)
                    except StopIteration as stop:
                        new_body = independent.copy_pairs(part, stop.value).get(body.Name, stop.value)
                    report = getattr(self, "_shared_report", None)
                    if report is not None:
                        report["copies"].append("%s in %s" % (new_body.Label, body.Document.Label))
                    out[i] = placed.Placed(new_body, t.frame, t.where, occurrence=t.occurrence)
                    yield progress.Pause("body copied")
        return out

    def _row_states(self, candidates, result, one_sided):
        rows = []
        self._cut_blocked = {}
        result = result or {"reachable": set(), "waiting": [], "bodies": [], "column": None, "frame": None}
        reachable, frame, column = result["reachable"], result["frame"], result["column"]
        crossed = self.crossed_rows(result)
        waited = {target_key(b) for b in result["waiting"]}
        unasked = {target_key(b) for b in column.unasked(result["bodies"])} if column is not None else set()
        in_reach = [placed.body_of(b) for b, _text in candidates if target_key(b) in reachable and not placed.is_plain(b)]
        fed, bad_of = self._reach_facts(in_reach)
        from hybriddesign.ops import broken
        from hybriddesign.gui import agent_lock
        for b, text in candidates:
            name = target_key(b)
            self._cut_targets[name] = b
            can = name in reachable
            body = placed.body_of(b)
            locked = agent_lock.held(body.Document) if can else ""
            if locked:
                self._cut_blocked[name] = (locked, "")
                rows.append((name, "%s  (with the agent)" % text, False))
                continue
            bad = bad_of.get((body.Document.Name, body.Name)) if can else None
            feeds = fed.get((body.Document.Name, body.Name)) if can else None
            if bad is not None:
                self._cut_blocked[name] = ("%s cannot be cut: %s" % (body.Label, broken.describe(bad)),
                                           broken.hint(bad))
                rows.append((name, "%s  (%s is broken)" % (text, bad.Label), False))
                continue
            if feeds is not None:
                rows.append((name, "%s  (%s is built from it)" % (text, feeds.Label), False))
                continue
            if can:
                suffix = ""
            elif name in waited:
                suffix = "  (being looked at)"
            elif name in unasked:
                suffix = "  (out of the cut's reach)"
            elif name not in crossed:
                suffix = "  (the profile misses it)"
            elif one_sided and frame is not None and self._all_behind(b, frame):
                suffix = "  (behind the profile)"
            else:
                suffix = "  (beyond the cut distance)"
            rows.append((name, text + suffix, can))
        return rows

    def _all_behind(self, body, frame):
        try:
            obj, subs = extrude._profile_parts(self._profile_arg())
            pieces = extrude.material_along(obj, subs, body, frame[0], frame[1])
        except Exception as exc:
            App.Console.PrintLog("[HD] side of %s under the profile not read: %s\n" % (getattr(body, "Label", "?"), exc))
            return extrude._side_of(body, frame[0], frame[1]) < 0
        return bool(pieces) and all(far <= extrude.TOL for _near, far in pieces)

    def _reach_facts(self, bodies):
        from hybriddesign.ops import broken
        keys = tuple(sorted((b.Document.Name, b.Name) for b in bodies))
        memo_key = (getattr(self._source, "_revision", None), keys)
        memo = getattr(self, "_reach_memo", None)
        if memo is not None and memo[0] == memo_key and memo_key[0] is not None:
            return memo[1]
        fed = extrude.fed_bodies(bodies)
        bad_of = {}
        stopped = {}
        for b in bodies:
            name = b.Document.Name
            if name not in stopped:
                stopped[name] = any(broken.is_broken(o) for o in b.Document.Objects)
            bad = broken.stopping(b) if stopped[name] else None
            if bad is not None:
                bad_of[(name, b.Name)] = bad
        self._reach_memo = (memo_key, (fed, bad_of))
        return fed, bad_of

    def _show_rows(self, rows, checks):
        unchecked = QtCore.Qt.Unchecked
        keys = [name for name, _text, _can in rows]
        current = [self.cut_list.item(i).data(QtCore.Qt.UserRole) for i in range(self.cut_list.count())]
        if current and current == keys:
            for i, (name, text, can) in enumerate(rows):
                item = self.cut_list.item(i)
                if item.text() != text:
                    item.setText(text)
                enabled = bool(item.flags() & QtCore.Qt.ItemIsEnabled)
                if enabled != can:
                    item.setFlags(item.flags() | QtCore.Qt.ItemIsEnabled if can else
                                  item.flags() & ~QtCore.Qt.ItemIsEnabled)
                state = checks.get(name, QtCore.Qt.Checked) if can else unchecked
                if item.checkState() != state:
                    item.setCheckState(state)
        else:
            self.cut_list.clear()
            for name, text, can in rows:
                item = QtWidgets.QListWidgetItem(text)
                flags = item.flags() | QtCore.Qt.ItemIsUserCheckable
                if not can:
                    flags &= ~QtCore.Qt.ItemIsEnabled
                item.setFlags(flags)
                item.setCheckState(checks.get(name, QtCore.Qt.Checked) if can else unchecked)
                item.setData(QtCore.Qt.UserRole, name)
                self.cut_list.addItem(item)

    def reachable_rows(self):
        return [i for i in range(self.cut_list.count())
                if self.cut_list.item(i).flags() & QtCore.Qt.ItemIsEnabled]

    def _frozen_input(self, name):
        frozen = getattr(self, "_frozen", None)
        return frozen.get(name) if (frozen is not None and self._finished) else None

    def _direction(self):
        return self._frozen_input("direction") or DIRECTION_CODES[self.direction.currentIndex()]

    def _extent(self):
        return self._frozen_input("extent") or EXTENT_CODES[self.extent.currentIndex()]

    def _operation(self):
        return self._frozen_input("operation") or OPERATION_CODES[self.operation.currentIndex()]

    def occurrence_applies(self):
        return self._operation() not in ("cut", "intersect") and not makes_component_beside(self)

    def reopen_after(self, reason):
        values = self.values()
        QtCore.QTimer.singleShot(0, lambda: reopen_extrude(values, reason))
        return True

    def validate(self):
        self._waits = False
        self.update_to_note()
        if not self.profile.items:
            return "Select a profile"
        owners = self._profile_owners()
        if len(owners) > 1:
            return PROFILES_FROM_ONE % ", ".join(o.Label for o in owners)
        extent = self._extent()
        operation = self._operation()

        obj, subs = extrude._profile_parts(self._profile_arg())
        problem = extrude.profile_problem(obj, subs)
        if problem:
            return sentence(*problem)
        if extent == "to_object" and not self.to_object.items:
            return "Select the face or body to extrude up to"
        if abs(self._start_offset()) > 1e-9 and abs(self.taper.hd_value()) > 1e-9:
            return sentence("Taper Angle with a start offset is not available",
                            "Set Taper Angle to 0, or start at the profile plane")
        if extent == "distance":
            try:
                extrude._refuse_zero_length(self.distance.hd_value(), self.distance2.hd_value(),
                                            self._direction(), extent)
            except HDError as exc:
                return sentence(exc.message, exc.hint)
        if extent == "to_object":
            try:
                extrude._face_target(self.to_object.first.ref, obj, subs)
            except HDError as exc:
                return sentence(exc.message, exc.hint)
        if operation in ("cut", "intersect"):
            self.fill_cut_list(refresh=False)
            if self.column_work.waiting():
                return self._still_looking()
            if not self.reachable_rows():
                return self._nothing_in_reach()
            if not self._ticked_targets():
                return "Tick at least one body under Objects To Cut"
        elif operation == "join":
            from hybriddesign.ops import broken
            target = getattr(self, "_join_target", None)
            bad = broken.stopping(target) if target is not None and extrude._has_material(target) else None
            if bad is not None:
                return sentence("%s cannot take the Join: %s" % (target.Label, broken.describe(bad)), broken.hint(bad))
        if extent == "all" and operation != "cut":
            try:
                frame = self.sweep_frame()
            except HDError as exc:
                if self.column_work.waiting():
                    return self._still_looking()
                return sentence(exc.message, exc.hint)
            if (frame[2] or 0.0) + (frame[3] or 0.0) <= 1e-6:
                exc = extrude._nothing_in_the_way(obj, self._direction())
                return sentence(exc.message, exc.hint)
        return ""

    def _still_looking(self):
        self._waits = True
        text = self.column_work.text()
        return "%s. %s" % (text, self.OK_FOLLOWS) if self._ok_follows == self._input_key() else text

    def _reach_among(self):
        return None

    def _nothing_in_reach(self):
        blocked = list((getattr(self, "_cut_blocked", None) or {}).values())
        if blocked:
            return sentence(*blocked[0])
        try:
            obj, subs = extrude._profile_parts(self._profile_arg())
            params = dict(distance=self.distance.hd_value(), distance2=self.distance2.hd_value(),
                          direction=self._direction(), extent=self._extent(), measurement=self._measurement(),
                          flip=self.flip.isChecked())
            with extrude.hit_memo(self._hit_store(), stable=True):
                return sentence(*extrude._no_target_message(obj, subs, self.doc, params, self.sweep_frame(),
                                                            bodies=self._reach_among(), operation=self._operation()))
        except Exception as exc:
            App.Console.PrintLog("[HD] cut reach note skipped: %s\n" % exc)
            return "Nothing is within reach of the cut"

    def _has_length(self):
        lengths = [abs(self.distance.hd_value())]
        if self._direction() == "two":
            lengths.append(abs(self.distance2.hd_value()))
        return max(lengths) > 1e-7

    def apply(self):
        self._shared_pairs = []
        if self._background_wanted(self._operation()):
            self._source.ghost = None
            self._exact_job = self._background_job(self._apply_steps(True, self._inputs()))
            return
        extrude.run_job(self._apply_steps(False, self._inputs()))

    def _inputs(self):
        operation = self._operation()
        keys = []
        if operation in ("cut", "intersect"):
            keys = self._ticked_keys()

        store = self._hit_store() if operation in ("cut", "intersect") else None
        before = dict(getattr(self, "_cut_targets", {}))
        shared = None
        if operation not in ("cut", "intersect"):
            groups = []
        else:
            groups, shared = None, self._shared_inputs()
        join_with = None
        if operation == "join":
            try:
                prepared = self._prepared()
                if prepared is not None and prepared[0] is self._join_token:
                    join_with = self.joined_bodies()
            except Exception:
                join_with = None
        span = None
        if operation == "cut":
            try:
                prepared = self._prepared()
                frame = prepared[1]["frame"] if prepared is not None else None
                span = tuple(frame[1:]) if frame is not None else None
            except Exception:
                span = None
        self._frozen = dict(operation=operation, direction=self._direction(), extent=self._extent())

        off = self.validate() if operation in ("cut", "intersect") and not keys else ""
        self._last_inputs = inputs = dict(span=span, profile=self._profile_arg(), direction=self._direction(), extent=self._extent(), operation=operation, off=off,
                    keys=keys, store=store, before=before, groups=groups, shared=shared, distance=self.distance.hd_value(), distance2=self.distance2.hd_value(),
                    to_offset=self.to_offset.hd_value(), taper=self.taper.hd_value(), flip=self.flip.isChecked(),
                    measurement=self._measurement(), start_offset=self._start_offset(),
                    to_object=self.to_object.first.ref if self.to_object.first else None, join_with=join_with)
        return inputs

    def _apply_steps(self, background, inputs):
        profile = inputs["profile"]
        direction = inputs["direction"]
        extent = inputs["extent"]
        operation = inputs["operation"]
        objects_to_cut = None
        if background:
            yield ("closed", None)
        if operation in ("cut", "intersect") and inputs.get("targets"):
            store = inputs["store"]
            objects_to_cut = list(inputs["targets"])
        elif operation in ("cut", "intersect"):
            keys = list(inputs["keys"])
            store, before, groups = inputs["store"], inputs["before"], inputs["groups"]
            if groups is None:
                groups = []
                for g in self._shared_steps(keys, frozen=inputs["shared"]):
                    if g is not None:
                        groups.append(g)
                    yield progress.Pause("shared part decided")
            moved = set(p.key for g in groups for place_set in g.copies() for p in place_set)
            objects_to_cut = yield from self._checked_targets(keys, copied=moved)
            objects_to_cut = yield from self._carry_out_shared(objects_to_cut, keys, groups, store, before)
            if any(placed.is_plain(t) for t in objects_to_cut):
                objects_to_cut = yield from self._plain_to_bodies(objects_to_cut, profile, inputs.get("span"))

            active = context.body_of(self.ctx.get("body")) if self.ctx.get("body") is not None else None
            if active is not None and any(t is active for t in objects_to_cut):
                objects_to_cut = [active] + [t for t in objects_to_cut if t is not active]
            if not objects_to_cut:
                raise HDError(inputs["off"]) if inputs.get("off") else HDError(
                    "None of the bodies ticked under Objects To Cut is there any more", "Tick them again")
        to_object = inputs["to_object"]
        body = self.ctx.get("body")

        if operation == "join" and body is not None and not extrude._has_material(context.body_of(body) or body):
            body = None

        memo_store = store if operation in ("cut", "intersect") else self._hit_store()
        pieces = []
        job_args = dict(body=body, direction=direction, distance2=inputs["distance2"], extent=extent,
                        to_object=to_object, to_offset=inputs["to_offset"], taper=inputs["taper"],
                        operation=operation, objects_to_cut=objects_to_cut, flip=inputs["flip"],
                        measurement=inputs["measurement"], start_offset=inputs["start_offset"], defer_pieces=pieces,
                        prepare_all=bool(background))
        if operation == "join" and inputs.get("join_with") is not None:
            job_args["join_with"] = list(inputs["join_with"])
        elif operation == "join":
            job_args["join_among"] = bodies_here(self)
        if operation in ("new_body", "new_component"):
            job_args["place"] = copy_place(self)
        if operation == "new_component":
            job_args.update(component_place(self))
        try:
            if background:
                features = yield from self._extrude_steps(profile, inputs["distance"], job_args, memo_store)
            else:
                with extrude.hit_memo(memo_store, stable=True), self.working(len(objects_to_cut or [])):
                    features = extrude.extrude(profile, inputs["distance"], **job_args)
        except Exception:
            if getattr(self, "_shared_report", None) and self._shared_report.get("copies"):
                from hybriddesign.gui import independent
                QtCore.QTimer.singleShot(0, independent.sweep)
            self._shared_report = None
            raise

        visibility.hide_consumed(features)
        hide_profile_sketch(profile)
        if pieces:
            if background:
                yield from self._split_pieces(pieces)
            else:
                self._finish_later = self._split_pieces(pieces)
        else:
            self._say_shared()
        if operation in ("cut", "intersect") and getattr(self, "_carried_place", None) is not None:
            self.ctx["tx"].occurrence = self._carried_place

    def _extrude_steps(self, profile, distance, job_args, memo_store):
        job = extrude.extrude_job(profile, distance, **job_args)
        planned = False
        while True:
            with extrude.hit_memo(memo_store, stable=not planned):
                try:
                    step = next(job)
                except StopIteration as stop:
                    return stop.value or []
            if isinstance(step, extrude.Planned):
                planned = True

                for i, pair in enumerate(self._shared_pairs or []):
                    if i:
                        yield from self._passed(job, memo_store, progress.Pause("preview follows a copy"))
                    self.gpu_rebind([pair])
            yield from self._passed(job, memo_store, step)

    @staticmethod
    def _passed(job, memo_store, step):
        try:
            yield step
        except BaseException as exc:
            with extrude.hit_memo(memo_store):
                job.throw(exc)
            raise

    def _background_wanted(self, operation):
        return operation in ("cut", "intersect")

    def _background_job(self, steps, values=None):
        from hybriddesign.gui import background
        panel = self
        tx = self.ctx.get("tx")

        def docs():
            names = set(d.Name for d in (tx.documents() if tx is not None else [self.doc]))
            try:
                if tx is not None and tx.view_doc is not None:
                    names.add(tx.view_doc.Name)
            except Exception:
                pass
            return names

        def on_end(state, error):
            if state != "done" and getattr(panel, "_shared_report", None) and panel._shared_report.get("copies"):
                from hybriddesign.gui import independent
                QtCore.QTimer.singleShot(0, independent.sweep)
            panel._shared_report = None if state != "done" else panel._shared_report

        values = values if values is not None else self.values()
        inputs = getattr(self, "_last_inputs", None)

        def restart(planned):
            from hybriddesign.gui import context_gui
            if inputs is None:
                return None
            old = self.ctx.get("tx")
            tx = context_gui.Transaction(old.doc, old.name, view_doc=old.view_doc)
            tx.inherit(old)
            tx.begin()
            for d in old.others:
                tx.include(d)
            self.ctx.update(tx=tx, commit=tx.commit, abort=tx.abort)
            fresh = dict(inputs)
            fresh["store"] = {}
            fresh["targets"] = list(planned.targets) if planned is not None else None
            if fresh["targets"] and not all(_alive(t) for t in fresh["targets"]):
                fresh["targets"] = None
            return self._background_job(self._apply_steps(True, fresh), values)
        return background.Job("Extrude %s" % ("Cut" if self._operation() == "cut" else "Intersect"), steps, [],
                              self.ctx["commit"], self.ctx["abort"], docs=docs, preview=None, on_end=on_end,
                              reopen=lambda reason=None: reopen_extrude(values, reason), restart=restart,
                              forget=tx.forget if tx is not None else None)

    def values(self):
        out = dict((name, getattr(self, name).currentIndex()) for name in VALUE_ROWS)
        out.update((name, getattr(self, name).hd_value()) for name in VALUE_BOXES)
        out["flip"] = self.flip.isChecked()
        out["to_object"] = list(self.to_object.items)
        out["profile"] = []
        for p in (self.profile.items or []):
            try:
                out["profile"].append((p.root.Document.Name, p.root.Name, selection_sub(p)))
            except Exception:
                continue
        return out

    def _split_pieces(self, pieces):
        from hybriddesign.gui import status
        for i, feature in enumerate(pieces, 1):
            try:
                label = context.body_of(feature).Label
            except Exception:
                label = "?"
            status.show("HybridDesign: Extrude: splitting %s into its pieces (%d of %d)" % (label, i, len(pieces)), 0)
            yield from extrude.separate_one_steps(feature)
            yield i
        status.clear_progress()
        self._say_shared()

    def _say_shared(self):
        report = getattr(self, "_shared_report", None)
        self._shared_report = None
        if not report:
            return
        parts = []
        copies = report.get("copies") or []
        if copies:
            parts.append("made %d part%s independent so each cut is only where you drew it: %s"
                         % (len(copies), "" if len(copies) == 1 else "s", ", ".join(copies)))
        for label, why in report.get("kept") or []:
            parts.append("%s could not be made independent (%s), so every place of it got the cut" % (label, why))
        if not parts:
            return
        line = "Extrude: " + "; ".join(parts)
        App.Console.PrintMessage("[HD] %s\n" % line)
        try:
            from hybriddesign.gui import status
            status.show("HybridDesign: " + line, 15000)
        except Exception:
            pass

    def show_progress(self, text):
        if self._finished:
            try:
                from hybriddesign.gui import status
                status.show("HybridDesign: " + text, 0)
            except Exception:
                pass
            return
        self.set_status(text)
        try:
            from hybriddesign.gui import status
            status.show("HybridDesign: " + text, 0)
            bar = Gui.getMainWindow().statusBar()

            bar.repaint()
            self.status.repaint()
        except Exception:
            pass

    @contextlib.contextmanager
    def working(self, steps):
        if steps < 2:
            yield
            return
        indicator = None
        try:
            indicator = App.Base.ProgressIndicator()
            indicator.start("HybridDesign: Extrude through %d bodies (Esc stops it)" % steps, steps)
            from hybriddesign.gui import responsiveness
            responsiveness.cancel_offered()
        except Exception as exc:
            App.Console.PrintLog("[HD] no progress bar for the extrude: %s\n" % exc)
            indicator = None

        def check():
            if indicator is None:
                return
            try:
                indicator.next(True)
            except RuntimeError:
                raise progress.Cancelled("Extrude stopped: nothing was changed", "Press OK to run it again")

        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            with progress.listening(self.show_progress), progress.cancellable(check):
                yield
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
            if indicator is not None:
                try:
                    indicator.stop()
                except Exception:
                    pass
            try:
                from hybriddesign.gui import status
                status.clear_progress()
            except Exception:
                pass

    def _checked_targets(self, keys, copied=()):
        targets = [getattr(self, "_cut_targets", {}).get(k) for k in keys]
        targets = [t for t in targets if t is not None]
        stay = [t for t in targets if target_key(t) not in set(copied)]
        partial = [d for d in self._target_files(stay) if d.Partial]
        for t in stay:
            occurrence = getattr(t, "occurrence", None) if placed.is_placed(t) else None
            if occurrence is not None:
                partial += [d for d in linked.partial_on_the_way(occurrence[0], occurrence[1],
                                                                 placed.body_of(t).Document)
                            if all(d is not x for x in partial)]
        tx = self.ctx.get("tx")
        if partial:
            view = self.view_doc or self.doc
            for i, d in enumerate(partial):
                if len(partial) > 1 or len(targets) > 1:
                    self.show_progress("Loading %s fully (%d of %d)" % (d.Label, i + 1, len(partial)))

                suspended = tx.suspend() if tx is not None else None
                try:
                    linked.reload_full(d, view)
                finally:
                    if tx is not None:
                        tx.resume(suspended)
                yield progress.Pause("file loaded fully")

            fresh = dict((target_key(t), t) for t, _text in self.cut_candidates())
            self._cut_targets = fresh
            targets = [fresh[k] for k in keys if k in fresh]
        others = self._target_files(targets)
        if tx is not None:
            for d in others:
                tx.include(d)
            if others and tx.view_doc is None:
                tx.view_doc = self.doc
        return targets

    def _plain_to_bodies(self, targets, profile, span):
        from hybriddesign.ops import external
        out = []
        count = sum(1 for t in targets if placed.is_plain(t))
        done = 0
        obj, subs = extrude._profile_parts(profile)
        for t in targets:
            if not placed.is_plain(t):
                out.append(t)
                continue
            done += 1
            self.show_progress("Turning %s into a body (%d of %d)" % (t.obj.Label, done, count))
            made = external.to_bodies(t.obj, self.doc)
            if len(made) > 1:
                with extrude.hit_memo({}, stable=True):
                    reached = extrude.bodies_hit(obj, subs, candidates=made, span=span) if span else made
                made = [b for b in made if any(b is r for r in reached)] or made[:1]
            out.extend(made)
            yield progress.Pause("part turned into a body")
        return out

    def _target_files(self, targets):
        out = []
        for t in targets:
            d = placed.body_of(t).Document
            if d is not self.doc and all(d is not o for o in out):
                out.append(d)
        return out


def open(ctx):
    ExtrudePanel(ctx).show()
