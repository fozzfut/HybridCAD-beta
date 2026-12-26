# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Section as a DISPLAY MODE: clip planes and view-only caps, and not one document object."""
import math
import time

import FreeCAD as App
from hybriddesign import main_thread

from hybriddesign import hatch, palette
from hybriddesign.gui import viewhook
from hybriddesign.ops import mesh_box
from hybriddesign.ops import section as ops_section

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF_CAPS = "SectionCaps"
PREF_BUDGET = "SectionCapBudget"
PREF_HATCH_MM = "SectionHatchSpacing"

PREF_HATCH_PX = "SectionHatchSpacingPx"
PREF_HATCH_INK = "SectionHatchDarkness"
PREF_OUTLINE = "SectionCapOutline"
PREF_OUTLINE_WIDTH = "SectionOutlineWidth"
PREF_SCREEN_HATCH = "SectionScreenHatch"

NODE_NAME = "HDSectionCaps"
CAP_CACHE_MAX = 400
BOX_CACHE_MAX = 4096


PROGRESS_GAP_S = 0.1
LIVE_INTERVAL_MS = 250


LIVE_BUDGET_S = 1.5

LIVE_CHECK_MS = 20.0
LIVE_FAST_MS = 45.0


FAST_BUDGET_MS = 1500.0


HATCH_SIZE = hatch.SIZE
HATCH_PERIOD = hatch.PERIOD
PERIODS_PER_TILE = HATCH_SIZE // HATCH_PERIOD
THIN_MM = hatch.THIN_MM
HATCH_WIDTH = 3.0


HATCH_INK = 0.15


HATCH_MM = 9.0


OUTLINE_WIDTH = 5.0


OUTLINE_WIDTH_DEFAULT = 1.5

OUTLINE_WIDTH_MIN = 1.0
OUTLINE_WIDTH_MAX = 6.0
OUTLINE_INK = (0.02, 0.03, 0.04)


OUTLINE_INK_DARK = (0.99, 0.99, 1.00)


HATCH_ZOOM_STEPS = (0.0625, 0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0)
HATCH_TARGET_PX = 12.0


HATCH_SPACING_PX = 11.3


HATCH_SHADER = """
#version 110
uniform sampler2D hatchTile;
uniform float tilePx;
void main() {
    vec4 tile = gl_TextureMatrix[0] * vec4(gl_FragCoord.xy / tilePx, 0.0, 1.0);
    float ink = texture2D(hatchTile, tile.xy).r;
    gl_FragColor = vec4(gl_Color.rgb * ink, gl_Color.a);
}
"""
AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
FACE = "Face"


def caps_enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF_CAPS, True)


def set_caps_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF_CAPS, bool(on))
    for state in _states.values():
        state.apply_caps_preference()
    return bool(on)


HATCH_SPACING_PX_RANGE = (3.0, 60.0)


def hatch_spacing_px():
    group = App.ParamGet(PREF_GROUP)
    value = group.GetFloat(PREF_HATCH_PX, -1.0)
    if value <= 0.0:
        old = group.GetFloat(PREF_HATCH_MM, -1.0)
        value = HATCH_SPACING_PX * old / HATCH_MM if old > 0.0 else HATCH_SPACING_PX
    return min(HATCH_SPACING_PX_RANGE[1], max(HATCH_SPACING_PX_RANGE[0], value))


def hatch_spacing_mm():
    return max(0.5, HATCH_MM * hatch_spacing_px() / HATCH_SPACING_PX)


def hatch_ink():
    return min(0.9, max(0.0, App.ParamGet(PREF_GROUP).GetFloat(PREF_HATCH_INK, HATCH_INK)))


def outline_enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF_OUTLINE, True)


def screen_hatch_enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF_SCREEN_HATCH, True)


def screen_period_px(spacing_px=None, pixel_ratio=1.0):
    spacing = hatch_spacing_px() if spacing_px is None else float(spacing_px)
    return max(3.0, spacing * max(1.0, float(pixel_ratio)))


_PROGRAMS = {}


def hatch_program(period_px):
    from pivy import coin
    key = round(float(period_px), 3)
    program = _PROGRAMS.get(key)
    if program is None:
        shader = coin.SoFragmentShader()
        shader.sourceType = coin.SoShaderObject.GLSL_PROGRAM
        shader.sourceProgram = HATCH_SHADER
        sampler = coin.SoShaderParameter1i()
        sampler.name = "hatchTile"
        sampler.value = 0
        tile = coin.SoShaderParameter1f()
        tile.name = "tilePx"
        tile.value = key * PERIODS_PER_TILE
        shader.parameter.set1Value(0, sampler)
        shader.parameter.set1Value(1, tile)
        program = coin.SoShaderProgram()
        program.shaderObject.set1Value(0, shader)
        program.setName("HDSectionHatchShader")
        _PROGRAMS[key] = program
    return program


def outline_width():
    width = App.ParamGet(PREF_GROUP).GetFloat(PREF_OUTLINE_WIDTH, OUTLINE_WIDTH_DEFAULT)
    return min(OUTLINE_WIDTH_MAX, max(OUTLINE_WIDTH_MIN, width))


def set_outline_width(width, remember=True):
    width = min(OUTLINE_WIDTH_MAX, max(OUTLINE_WIDTH_MIN, float(width)))
    if remember:
        App.ParamGet(PREF_GROUP).SetFloat(PREF_OUTLINE_WIDTH, width)
        _outline_width_now[0] = None
    else:
        _outline_width_now[0] = width
    for state in list(_states.values()):
        for node in list(state.cap_nodes) + list(state.keeping):
            node.set_line_width(width)
    return width


_outline_width_now = [None]


def width_in_force():
    return outline_width() if _outline_width_now[0] is None else _outline_width_now[0]


def set_hatch(spacing_mm=None, ink=None, outline=None, spacing_px=None):
    group = App.ParamGet(PREF_GROUP)
    if spacing_mm is not None and spacing_px is None:
        spacing_px = HATCH_SPACING_PX * float(spacing_mm) / HATCH_MM
    if spacing_px is not None:
        group.SetFloat(PREF_HATCH_PX, float(spacing_px))
    if ink is not None:
        group.SetFloat(PREF_HATCH_INK, float(ink))
    if outline is not None:
        group.SetBool(PREF_OUTLINE, bool(outline))
    for state in list(_states.values()):
        if state.on and caps_enabled():
            state.build_caps()
    return {"spacing_mm": hatch_spacing_mm(), "spacing_px": hatch_spacing_px(), "ink": hatch_ink(),
            "outline": outline_enabled()}


def zoom_spacing_mm(mm_per_pixel, base_mm=None, target_px=HATCH_TARGET_PX,
                    steps=HATCH_ZOOM_STEPS):
    base = hatch_spacing_mm() if base_mm is None else base_mm
    if mm_per_pixel <= 0:
        return base
    wanted = target_px * mm_per_pixel
    best = None
    for step in steps:
        spacing = base * step
        error = abs(math.log(spacing / wanted)) if wanted > 0 else abs(spacing)
        if best is None or error < best[0]:
            best = (error, spacing)
    return best[1]


def cap_budget_s():
    return max(1.0, App.ParamGet(PREF_GROUP).GetFloat(PREF_BUDGET, ops_section.DEFAULT_BUDGET_S))


DEFER_MS = 50


def _event_loop():
    try:
        from PySide import QtWidgets
        return QtWidgets.QApplication.instance() is not None
    except Exception:
        return False


class _Deferred(object):
    def __init__(self, start, delay_ms=DEFER_MS):
        from PySide import QtCore
        self.start = start
        self.job = None
        self.cancelled = False
        QtCore.QTimer.singleShot(int(delay_ms), self._go)

    @property
    def finished(self):
        return self.cancelled or (self.job is not None and self.job.finished)

    def _go(self):
        if not self.cancelled:
            self.job = self.start()

    def cancel(self):
        self.cancelled = True
        if self.job is not None:
            self.job.cancel()
        return self


def placement_for(axis, offset, flipped, centre):
    normal = list(AXES[axis])
    if flipped:
        normal = [-value for value in normal]
    base = list(centre)
    index = "XYZ".index(axis)
    base[index] = centre[index] + offset
    rotation = App.Rotation(App.Vector(0, 0, 1), App.Vector(*normal))
    return App.Placement(App.Vector(*base), rotation), tuple(base), tuple(normal)


def placement_on(picked, offset, flipped):
    normal = _unit(picked["normal"])
    base = tuple(picked["origin"][i] + normal[i] * offset for i in range(3))
    if flipped:
        normal = tuple(-value for value in normal)
    rotation = App.Rotation(App.Vector(0, 0, 1), App.Vector(*normal))
    return App.Placement(App.Vector(*base), rotation), base, normal


def _unit(vector):
    length = sum(float(v) * float(v) for v in vector) ** 0.5 or 1.0
    return tuple(float(v) / length for v in vector)


def hatch_image(size=HATCH_SIZE, period=HATCH_PERIOD, width=HATCH_WIDTH, ink=None,
                pattern=hatch.DEFAULT):
    return hatch.tile(pattern, size=size, period=period, width=width,
                      ink=HATCH_INK if ink is None else ink)


def seam_error(size=HATCH_SIZE, period=HATCH_PERIOD, width=HATCH_WIDTH, ink=None,
               pattern=hatch.DEFAULT):
    return hatch.seam_error(pattern, size=size, period=period, width=width,
                            ink=HATCH_INK if ink is None else ink)


def hatch_frame(normal, angle_deg, millimetres):
    u, v = _basis(normal)
    angle = math.radians(angle_deg)
    cosine, sine = math.cos(angle), math.sin(angle)

    step = 1.0 / max(millimetres * PERIODS_PER_TILE, 1e-6)
    turned_u = tuple((u[i] * cosine + v[i] * sine) * step for i in range(3))
    turned_v = tuple((-u[i] * sine + v[i] * cosine) * step for i in range(3))
    return turned_u, turned_v


def _basis(normal):
    reference = (0.0, 0.0, 1.0) if abs(normal[2]) < 0.9 else (1.0, 0.0, 0.0)
    u = (normal[1] * reference[2] - normal[2] * reference[1],
         normal[2] * reference[0] - normal[0] * reference[2],
         normal[0] * reference[1] - normal[1] * reference[0])
    length = sum(value * value for value in u) ** 0.5 or 1.0
    u = tuple(value / length for value in u)
    v = (normal[1] * u[2] - normal[2] * u[1],
         normal[2] * u[0] - normal[0] * u[2],
         normal[0] * u[1] - normal[1] * u[0])
    return u, v


def dark_theme():
    try:
        from hybriddesign.gui import theme
        return bool(theme.is_dark())
    except Exception:
        return False


def thin_enough_to_fill(points, normal, limit_mm=None):
    limit = THIN_MM if limit_mm is None else limit_mm
    if points is None or not len(points):
        return False
    import numpy as np
    u, v = _basis(normal)
    flat = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    along = flat @ np.asarray(u)
    across = flat @ np.asarray(v)
    return min(along.max() - along.min(), across.max() - across.min()) < limit


def part_looks(names, boxes=None):
    neighbours = {}
    if boxes:
        items = sorted(boxes)
        for i, one in enumerate(items):
            for other in items[i + 1:]:
                if _boxes_touch(boxes[one], boxes[other]):
                    neighbours.setdefault(one, set()).add(other)
                    neighbours.setdefault(other, set()).add(one)
    chosen = palette.looks(list(names), neighbours)

    angles = list(palette.HATCH_ANGLES)
    picked = hatch.assign_angles(
        list(names), neighbours, angles,
        lambda key: angles[chosen[key][1] % len(angles)])
    return {key: (colour, angles.index(picked[key]), spacing)
            for key, (colour, _angle, spacing) in chosen.items()}


NEIGHBOUR_GAP = 0.24 + 1e-6


def _boxes_touch(a, b, slack=NEIGHBOUR_GAP):
    return all(a[i] <= b[i + 3] + slack and b[i] <= a[i + 3] + slack for i in range(3))


_TEXTURES = {}


def texture_for(pattern, ink):
    from pivy import coin
    key = (pattern, round(float(ink), 4))
    texture = _TEXTURES.get(key)
    if texture is None:
        texture = coin.SoTexture2()
        texture.image.setValue(coin.SbVec2s(HATCH_SIZE, HATCH_SIZE), 1,
                               hatch_image(ink=ink, pattern=pattern))
        texture.model = coin.SoTexture2.MODULATE
        texture.wrapS = coin.SoTexture2.REPEAT
        texture.wrapT = coin.SoTexture2.REPEAT
        _TEXTURES[key] = texture
    return texture


class CapNode(object):
    def __init__(self, normal, hatched=True, dark=None, spacing_mm=None, ink=None,
                 outline=None, period_px=None):
        from pivy import coin
        self.normal = tuple(normal)

        self.period_px = (None if not hatched or not screen_hatch_enabled()
                          else float(period_px) if period_px is not None else screen_period_px())
        self.dark = dark_theme() if dark is None else bool(dark)
        self.spacing_mm = hatch_spacing_mm() if spacing_mm is None else float(spacing_mm)
        self.ink = hatch_ink() if ink is None else float(ink)
        self.outline = outline_enabled() if outline is None else bool(outline)

        self.line_style = coin.SoDrawStyle()
        self.line_style.lineWidth = width_in_force()

        kind = coin.SoType.fromName("SoSkipBoundingGroup")
        holder = None if kind.isBad() else kind.createInstance()
        if holder is None:
            holder = coin.SoGroup()
        holder.setName(NODE_NAME)
        self.node = holder
        root = coin.SoSeparator()
        holder.addChild(root)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(pick)

        lighting = coin.SoLightModel()
        lighting.model = coin.SoLightModel.BASE_COLOR
        root.addChild(lighting)
        if hatched:
            quality = coin.SoComplexity()

            quality.textureQuality = 0.4
            root.addChild(quality)
        self.hatched = hatched
        hints = coin.SoShapeHints()
        hints.vertexOrdering = coin.SoShapeHints.UNKNOWN_ORDERING
        hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
        root.addChild(hints)
        self.body = coin.SoGroup()
        root.addChild(self.body)
        self.parts = {}
        self.looks = {}
        self.patterns = {}
        self.coordinates = {}
        self.angles = {}

    def add(self, name, points, triangles, look=None, outline=None, pattern=None):
        from pivy import coin
        if name in self.parts:
            self.remove(name)
        colour_index, angle_index, spacing_index = look or palette.look(name)
        colour = palette.colour(colour_index, self.dark)
        pattern = pattern or hatch.DEFAULT
        if pattern != "solid" and thin_enough_to_fill(points, self.normal):
            pattern = "solid"
        separator = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor.setValue(coin.SbColor(*colour))
        separator.addChild(material)
        shaded = separator
        if self.hatched:
            separator.addChild(texture_for(pattern, self.ink))
            fixed = hatch.fixed_angle(pattern)
            angle = (palette.HATCH_ANGLES[angle_index % len(palette.HATCH_ANGLES)]
                     if fixed is None else fixed)
            multiplier = palette.HATCH_SPACINGS[spacing_index % len(palette.HATCH_SPACINGS)]

            frame = coin.SoTextureCoordinatePlane()
            direction_s, direction_t = hatch_frame(self.normal, 0.0, self.spacing_mm)
            frame.directionS = coin.SbVec3f(*direction_s)
            frame.directionT = coin.SbVec3f(*direction_t)
            separator.addChild(frame)
            turn = coin.SoTexture2Transform()
            turn.rotation = math.radians(hatch.tile_angle(pattern) - angle)
            scale = hatch.line_spacing(pattern, HATCH_PERIOD) / HATCH_PERIOD / multiplier
            turn.scaleFactor = coin.SbVec2f(scale, scale)
            separator.addChild(turn)
            self.angles[name] = angle
            if self.period_px is not None:
                shaded = coin.SoSeparator()
                shaded.addChild(hatch_program(self.period_px))
                separator.addChild(shaded)
        coordinates = coin.SoCoordinate3()

        coordinates.point.setValues(0, len(points), [tuple(p) for p in points])
        shaded.addChild(coordinates)
        behind = coin.SoPolygonOffset()
        behind.factor, behind.units = 1.0, 1.0
        shaded.addChild(behind)
        self.coordinates[name] = coordinates
        faces = coin.SoIndexedFaceSet()
        indices = []
        for triangle in triangles:
            indices.extend([triangle[0], triangle[1], triangle[2], -1])
        faces.coordIndex.setValues(0, len(indices), indices)
        shaded.addChild(faces)
        if self.outline and outline:
            separator.addChild(self._outline_node(outline))
        self.body.addChild(separator)
        self.parts[name] = separator
        self.looks[name] = (colour_index, angle_index, spacing_index)
        self.patterns[name] = pattern
        return separator

    def _outline_node(self, polylines):
        from pivy import coin
        contour = coin.SoSeparator()
        no_texture = coin.SoTexture2()
        contour.addChild(no_texture)
        lighting = coin.SoLightModel()
        lighting.model = coin.SoLightModel.BASE_COLOR
        contour.addChild(lighting)
        material = coin.SoMaterial()
        ink = OUTLINE_INK_DARK if self.dark else OUTLINE_INK
        material.diffuseColor.setValue(coin.SbColor(*ink))
        material.emissiveColor.setValue(coin.SbColor(*ink))
        contour.addChild(material)
        contour.addChild(self.line_style)
        points, counts = [], []
        for polyline in polylines:
            points.extend(polyline)
            counts.append(len(polyline))
        coordinates = coin.SoCoordinate3()
        coordinates.point.setValues(0, len(points), [tuple(p) for p in points])
        contour.addChild(coordinates)
        lines = coin.SoLineSet()
        lines.numVertices.setValues(0, len(counts), counts)
        contour.addChild(lines)
        return contour

    def set_line_width(self, width):
        if abs(self.line_style.lineWidth.getValue() - width) > 1e-6:
            self.line_style.lineWidth = width
        return width

    def line_width(self):
        return float(self.line_style.lineWidth.getValue())

    def face_points(self, name):
        coordinates = self.coordinates.get(name)
        if coordinates is None:
            return []
        field = coordinates.point
        return [tuple(field[i].getValue()) for i in range(field.getNum())]

    def remove(self, name):
        self.coordinates.pop(name, None)
        self.angles.pop(name, None)
        separator = self.parts.pop(name, None)
        self.looks.pop(name, None)
        self.patterns.pop(name, None)
        if separator is not None and self.body.findChild(separator) >= 0:
            self.body.removeChild(separator)
        return separator is not None

    def clear(self):
        for name in list(self.parts):
            self.remove(name)
        return True

    def count(self):
        return len(self.parts)

    def appearance(self):
        out = {}
        for name, (colour_index, angle_index, spacing_index) in self.looks.items():
            pattern = self.patterns.get(name, hatch.DEFAULT)
            fixed = hatch.fixed_angle(pattern)
            angle = (palette.HATCH_ANGLES[angle_index % len(palette.HATCH_ANGLES)]
                     if fixed is None else fixed)
            out[name] = (palette.names()[colour_index % len(palette.PASTELS)], angle,
                         round(self.spacing_mm * palette.HATCH_SPACINGS[
                             spacing_index % len(palette.HATCH_SPACINGS)], 3), pattern)
        return out


class SectionState(object):
    def __init__(self, view):
        self.view = view
        self.on = False
        self.axis = "X"
        self.offset = 0.0
        self.flipped = False
        self.picked = None
        self.box = None
        self.three = False
        self.manipulator = False
        self.cap_nodes = []
        self.extra_planes = []
        self.queue = []
        self.job = None
        self.last_result = {}
        self.feature = None
        self.materials = {}
        self.looks = {}
        self.totals = {}
        self.dragging = False
        self.live = False
        self.last_live = 0.0
        self.keeping = []
        self.fresh = []
        self.workspace = None
        self.drag_boxes = {}
        self.part_objects = {}
        self.fast_caps = 0
        self.live_stamps = {}
        self.on_done = None
        self.on_shown = None
        self.on_progress = None
        self.pass_boxes = {}
        self.pass_serial = None
        self.waiting = set()
        self.waiting_for = []
        self.on_switched = None
        self.on_cutting = None
        self._cut_said = 0.0
        self.pass_owed = False
        self.refined = set()
        self.refining = 0
        self.started_at = 0.0

        self.cap_cache = ops_section.PartCache(CAP_CACHE_MAX)

        self.box_cache = mesh_box.ShapeBoxes(BOX_CACHE_MAX)
        self.part_identity = {}
        self.part_documents = {}
        self.reused = 0
        self.centre = (0.0, 0.0, 0.0)
        self.span = 100.0
        self.measure()

    def measure(self):
        box = viewhook.scene_box(self.view)
        self.box = box
        self.centre = viewhook.box_centre(box)
        if box is None:
            self.span = 100.0
        else:
            low, high = box
            self.span = max(max(high[i] - low[i] for i in range(3)), 1e-3)
        return self.span

    def mm_per_pixel(self):
        try:
            camera = self.view.getCameraNode()
            height = float(camera.height.getValue()) if hasattr(camera, "height") else self.span
            pixels = float(self.view.getSize()[1])
        except Exception:
            return 0.0
        return height / pixels if pixels else 0.0

    def hatch_spacing(self):
        return zoom_spacing_mm(self.mm_per_pixel())

    def hatch_period_px(self):
        try:
            ratio = float(self.widget().devicePixelRatioF())
        except Exception:
            ratio = 1.0
        return screen_period_px(pixel_ratio=ratio)

    def plane(self):
        if self.axis == FACE and self.picked:
            return placement_on(self.picked, self.offset, self.flipped)
        return placement_for(self.axis if self.axis in AXES else "X", self.offset, self.flipped, self.centre)

    def _plane_set(self):
        if self.axis == FACE and self.picked:
            _placement, base, normal = placement_on(self.picked, self.offset, False)
            out = [(FACE, base, normal)]
            if self.three:
                u, v = _basis(normal)
                out += [(FACE + "-u", base, u), (FACE + "-v", base, v)]
            return out
        out = []
        for axis in ([self.axis] if not self.three
                     else [self.axis] + [a for a in "XYZ" if a != self.axis]):
            offset = self.offset if axis == self.axis else 0.0
            _placement, base, normal = placement_for(axis, offset, False, self.centre)
            out.append((axis, base, normal))
        return out

    def planes(self):
        out = []
        eye = self.eye()
        for axis, base, normal in self._plane_set():
            flipped = self.flipped
            if self.three and eye is not None:
                towards = sum((eye[i] - base[i]) * normal[i] for i in range(3))
                flipped = (towards < 0.0) != bool(self.flipped)
            if flipped:
                normal = tuple(-value for value in normal)
            out.append((axis, tuple(base), tuple(normal)))
        return out

    def eye(self):
        try:
            return tuple(float(v) for v in
                         self.view.getCameraNode().position.getValue().getValue())
        except Exception:
            return None

    @property
    def cap_node(self):
        return self.cap_nodes[0] if self.cap_nodes else None

    def cap_parts(self):
        return sum(node.count() for node in self.cap_nodes)

    def appearance(self):
        out = {}
        for node in self.cap_nodes:
            out.update(node.appearance())
        return out

    def limits(self):
        if self.axis == FACE and self.picked:
            if self.box is None:
                return -self.span, self.span
            normal = _unit(self.picked["normal"])
            origin = self.picked["origin"]
            low, high = self.box
            reach = [sum((corner[i] - origin[i]) * normal[i] for i in range(3))
                     for corner in [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1])
                                    for z in (low[2], high[2])]]
            return min(0.0, min(reach)), max(0.0, max(reach))
        return -self.span / 2.0, self.span / 2.0

    def enable(self, on=True):
        was = self.on
        placement, _base, _normal = self.plane()
        self.view.toggleClippingPlane(1 if on else 0, False, not self.manipulator, placement)
        self.on = bool(on) and bool(self.view.hasClippingPlane())
        if on:
            _release_on_change.discard(id(self))
            self._sync_extra_planes()
            if self.on and caps_enabled():
                from hybriddesign.gui import section_process
                section_process.prestart()
        else:
            from hybriddesign.gui import section_process
            section_process.close_standby()
            self._drop_extra_planes()
            self.cancel_caps()
            self.clear_caps()

            _release_on_change.add(id(self))
            _watch_documents()
        from hybriddesign.gui import one_side
        one_side.look_at_views()
        if self.on != was and self.on_switched is not None:
            self.on_switched(self.on)
        return self.on

    def release_scene(self):
        from hybriddesign.gui import section_fast
        section_fast.forget()
        self.box_cache.clear()
        self.part_identity.clear()
        self.pass_boxes = {}

    def update_plane(self):
        if not self.on:
            return False
        placement, base, normal = self.plane()
        if self.dragging and self._move_clip_plane(base, normal):
            self._sync_extra_planes()
            return True
        self.view.toggleClippingPlane(0, False, True, placement)
        self.view.toggleClippingPlane(1, False, not self.manipulator, placement)
        self._sync_extra_planes()
        if not self.dragging:
            self.clear_caps()
        return True

    def face_the_cut(self):
        eye = self.eye()
        if eye is None:
            return False
        _placement, base, normal = self.plane()
        towards = sum((eye[i] - base[i]) * normal[i] for i in range(3))
        if towards > 0:
            return False
        self.flipped = not self.flipped
        self.update_plane()
        return True

    def flip(self):
        self.flipped = not self.flipped
        self.update_plane()
        return self.flipped

    def set_axis(self, axis):
        if axis == FACE and not self.picked:
            axis = self.axis
        new = axis if (axis in AXES or axis == FACE) else "X"
        if (new == FACE) != (self.axis == FACE):
            self.offset = 0.0
        self.axis = new
        self.update_plane()
        return self.axis

    def set_plane(self, picked):
        self.picked = {"origin": tuple(float(v) for v in picked["origin"]),
                       "normal": _unit(picked["normal"]), "ref": str(picked.get("ref") or "")}
        self.axis = FACE
        self.offset = 0.0
        self.flipped = False
        self.update_plane()
        return self.picked

    def set_offset(self, offset):
        self.offset = float(offset)
        self.update_plane()
        return self.offset

    def set_three(self, on):
        self.three = bool(on)
        if self.on:
            self._sync_extra_planes()
            self.clear_caps()
        return self.three

    def set_manipulator(self, on):
        self.manipulator = bool(on)
        return self.update_plane() if self.on else self.manipulator

    def _clip_plane_node(self):
        from pivy import coin
        from hybriddesign.gui import hover_gate

        root = hover_gate.selection_root(self.view)
        for index in range(root.getNumChildren() if root is not None else 0):
            child = root.getChild(index)
            if child.isOfType(coin.SoClipPlane.getClassTypeId()):
                return coin.cast(child, "SoClipPlane")
        return None

    def _move_clip_plane(self, base, normal):
        try:
            from pivy import coin
            node = self._clip_plane_node()
            if node is None:
                return False
            node.plane.setValue(coin.SbPlane(coin.SbVec3f(*[-value for value in normal]),
                                             coin.SbVec3f(*base)))
            node.on.setValue(True)
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] section: clip plane not moved (%s)\n" % exc)
            return False

    def _scene_graph(self):
        return self.view.getSceneGraph()

    def _drop_extra_planes(self):
        root = self._scene_graph()
        for node in self.extra_planes:
            try:
                if root.findChild(node) >= 0:
                    root.removeChild(node)
            except Exception:
                pass
        self.extra_planes = []

    def _sync_extra_planes(self):
        from pivy import coin
        self._drop_extra_planes()
        if not self.three or not self.on:
            return 0
        root = self._scene_graph()
        for _axis, base, normal in self.planes()[1:]:
            node = coin.SoClipPlane()

            node.plane.setValue(coin.SbPlane(coin.SbVec3f(*[-value for value in normal]),
                                             coin.SbVec3f(*base)))
            node.on.setValue(True)
            root.insertChild(node, 0)
            self.extra_planes.append(node)
        return len(self.extra_planes)

    def _render_root(self):
        return self.view.getSceneGraph()

    def clear_caps(self, keep=None):
        root = self._render_root()

        kept = {root.findChild(node.node) for node in (keep or [])}
        removed = 0
        for index in range(root.getNumChildren() - 1, -1, -1):
            child = root.getChild(index)
            if child.getName().getString() == NODE_NAME and index not in kept:
                root.removeChild(index)
                removed += 1
        self.cap_nodes = list(keep or [])
        return removed

    def cancel_caps(self):
        self.queue = []
        if self.job is not None:
            self.job.cancel()
            self.job = None
            return True
        return False

    def forget_document(self, doc_name):
        parts = [part for part, owner in self.part_documents.items() if owner == doc_name]
        self.cap_cache.forget(parts)
        self.box_cache.clear()
        for part in parts:
            self.part_identity.pop(part, None)
            self.part_objects.pop(part, None)
            self.part_documents.pop(part, None)
            self.drag_boxes.pop(part, None)
        return len(parts)

    def documents(self):
        import FreeCADGui as Gui
        mine = []
        for name in App.listDocuments():
            try:
                gui_document = Gui.getDocument(name)
                views = gui_document.mdiViewsOfType("Gui::View3DInventor") if gui_document else []
            except Exception:
                continue
            for view in views:
                try:
                    if viewhook.key(viewhook.graphics_view(view)) == viewhook.key(self.widget()):
                        mine.append(name)
                        break
                except Exception:
                    continue
        return mine or list(App.listDocuments())

    def widget(self):
        return viewhook.graphics_view(self.view)

    def crossing_parts(self, base=None, normal=None, boxes=None):
        from hybriddesign.gui import section_fast
        if base is None or normal is None:
            _placement, base, normal = self.plane()
        shapes = {}
        seen = set()
        walked = []
        with self.box_cache.scene_pass():
            for name in self.documents():
                document = App.getDocument(name)
                try:
                    import FreeCADGui as Gui
                    gui_document = Gui.getDocument(name)
                except Exception:
                    continue
                walked.append(name)

                def visible(item, gui_document=gui_document):
                    view_object = gui_document.getObject(item.Name)
                    return view_object is not None and bool(getattr(view_object, "Visibility", False))

                drawn_memo = {}

                objects = document.Objects
                for index, obj in enumerate(objects):
                    if index % 64 == 0:
                        self._cutting("Reading the parts the plane may cross: %d of %d" % (index, len(objects)))

                    source = ops_section.cap_source(obj, visible, drawn_memo)
                    if source is None:
                        continue
                    shape, placement = source
                    key = "%s__%s" % (name, obj.Name)

                    identity = ops_section.Identity(shape, placement)
                    previous = self.part_identity.get(key)
                    if previous is None or not previous.same(identity):
                        self.cap_cache.renew(key, identity)
                        section_fast.renew(key, identity)
                    self.part_identity[key] = identity
                    seen.add(key)
                    corners = self.box_cache.corners(shape, placement)
                    if boxes is not None:
                        boxes[key] = corners
                    self.part_objects[key] = obj
                    self.part_documents[key] = name
                    if not ops_section.straddles(corners, base, normal):
                        continue

                    shapes[key] = ops_section.world_shape(obj, shape, placement)

        for key in [key for key in self.part_identity if key not in seen]:
            del self.part_identity[key]
        section_fast.retain(walked, seen)
        return shapes

    def begin_drag(self):
        self.dragging = True
        self.last_live = 0.0
        self.close_workspace()
        self.drag_boxes = {}
        from hybriddesign.gui import section_fast

        unchanged = bool(self.pass_boxes) and self.pass_serial == _scene_serial[0]
        if not unchanged:
            section_fast.distrust()
        if self.on and caps_enabled():
            try:
                from hybriddesign.gui import section_process
                shapes = {}
                for _axis, base, normal in self.planes():
                    if unchanged:
                        self.drag_boxes = dict(self.pass_boxes)
                        for name, corners in self.drag_boxes.items():
                            obj = self.part_objects.get(name)
                            if (obj is not None and ops_section.straddles(corners, base, normal)
                                    and not self._fast_mesh_ready(name, trust=True)):
                                shapes[name] = ops_section.world_shape(obj)
                    else:
                        shapes.update(self.crossing_parts(base, normal, self.drag_boxes))

                shapes = {name: shape for name, shape in shapes.items()
                          if not self._fast_mesh_ready(name)}
                if shapes:
                    self.workspace = section_process.Workspace(shapes, self.span)
            except Exception as exc:
                self.workspace = None
                App.Console.PrintLog("[HD] section: no drag workspace (%s)\n" % exc)
        return True

    def close_workspace(self):
        if self.workspace is not None:
            try:
                self.workspace.close()
            except Exception:
                pass
            self.workspace = None
        return True

    def drag_to(self, offset):
        self.set_offset(offset)
        if not caps_enabled():
            return False
        now = time.monotonic() * 1000.0
        if now - self.last_live < LIVE_INTERVAL_MS:
            return False
        self.last_live = now
        self.build_caps(live=True)
        return True

    def end_drag(self, on_done=None, on_shown=None):
        self.dragging = False
        self.last_live = 0.0
        job = self.build_caps(on_done=on_done, on_shown=on_shown)
        self.close_workspace()
        return job

    def build_caps(self, on_done=None, live=False, on_shown=None):
        self.on_done = None
        self.on_shown = None
        self.pass_owed = False
        self.waiting = set()
        self.cancel_caps()

        self.keeping = list(self.cap_nodes) if live else []
        self.clear_caps(keep=self.keeping)
        self.live = bool(live)
        self.on_shown = on_shown
        if not self.on or not caps_enabled():
            self._fire_shown({})
            return None
        boxes = {}
        planes = self.planes()
        per_plane = []
        serial = _scene_serial[0]
        for axis, base, normal in planes:
            if live and (self.workspace is not None or self.drag_boxes):
                boxes = dict(self.drag_boxes)
                shapes = self._live_candidates(boxes, base, normal)
            else:
                shapes = self.crossing_parts(base, normal, boxes)
            per_plane.append((axis, base, normal, shapes))
        if not live:
            self.pass_boxes, self.pass_serial = dict(boxes), serial
        names = set()
        for _axis, _base, _normal, shapes in per_plane:
            names.update(shapes)
        if not names:
            self.clear_caps()
            self.keeping = []
            self.last_result = {"caps": {}, "requested": [], "skipped": [], "no_section": [],
                                "reused": [], "killed": False, "error": "", "elapsed_s": 0.0,
                                "planes": len(planes), "wall_s": 0.0, "cap_parts_shown": 0}
            self._fire_shown(self.last_result)
            if on_done is not None:
                on_done(self.last_result)
            return None

        self.looks = part_looks(names, {n: boxes[n] for n in names if n in boxes})
        self.queue = list(per_plane)
        self.fresh = []
        self.started_at = time.monotonic()
        self.totals = {"caps": {}, "requested": [], "skipped": [], "no_section": [], "reused": [],
                       "killed": False, "error": "", "planes": len(planes)}
        self.on_done = on_done
        self.refined = set()
        self.refining = sum(len([n for n in shapes if shapes[n] is not None]) for _a, _b, _c, shapes in per_plane)
        return self._next_plane()

    def _next_plane(self):
        from hybriddesign.gui import section_process
        while self.queue:
            axis, base, normal, shapes = self.queue.pop(0)

            node = self._live_node(normal) if self.live else None
            if node is None:
                node = CapNode(normal, spacing_mm=self.hatch_spacing(), period_px=self.hatch_period_px())
                self._render_root().addChild(node.node)
                self.cap_nodes.append(node)
            self.fresh.append(node)
            if not shapes:
                continue

            def show(name, payload, node=node):
                node.add(name, payload["points"], payload["triangles"], self.looks.get(name),
                         payload.get("outline"), self.material_of(name))

            keys = {name: ops_section.cache_key(name, base, normal)
                    for name, shape in shapes.items() if shape is not None}
            held = {name: self.part_identity.get(name) for name in keys}
            reused = {}
            for name in list(shapes):
                payload = self.cap_cache.get(keys[name], held[name]) if name in keys else None
                if payload is None:
                    continue
                if payload.get("stage") == "mesh" and not self.live:
                    show(name, payload)
                    continue
                reused[name] = payload
                if payload.get("points"):
                    show(name, payload)
                shapes.pop(name)
            self.reused += len(reused)
            self.totals["reused"].extend(sorted(reused))
            self.totals["requested"].extend(sorted(reused))
            for name, payload in reused.items():
                if payload.get("points"):
                    self.totals["caps"][name] = payload

            shown = self._fast_caps(shapes, base, normal, show, node)
            if not self.live and not self.queue:
                self.waiting = set(name for name in shapes if name not in shown)
                self.waiting_for = sorted(shapes)
                if not self.waiting:
                    self._fire_shown(dict(self.totals, refining=self.waiting_for))
            if self.live:
                for name in shown:
                    shapes.pop(name, None)
                if self.workspace is None:
                    shapes = {}
                else:
                    shapes = {name: shape for name, shape in shapes.items()
                              if name in self.workspace.names}

            def remember(name, payload):
                if name not in keys:
                    return
                self.cap_cache.put(keys[name], held[name], payload)

            def cached(name, payload, show=show):
                remember(name, payload)
                show(name, payload)
                if name in self.waiting:
                    self.waiting.discard(name)
                    if not self.waiting:
                        self._fire_shown(dict(self.totals, refining=self.waiting_for))
                if payload.get("stage") == "mesh":
                    return
                self.refined.add(name)
                if self.on_progress is not None:
                    try:
                        self.on_progress(len(self.refined), self.refining)
                    except Exception:
                        pass

            def finished(result, remember=remember):
                self.job = None
                for name in result.get("no_section", []):
                    remember(name, {"points": [], "triangles": [], "ms": 0.0})
                self.totals["caps"].update(result.get("caps", {}))
                self.totals["requested"].extend(result.get("requested", []))
                self.totals["skipped"].extend(result.get("skipped", []))
                self.totals["no_section"].extend(result.get("no_section", []))
                self.totals["killed"] = self.totals["killed"] or bool(result.get("killed"))
                self.totals["error"] = self.totals["error"] or result.get("error", "")
                self._next_plane()

            if not shapes:
                continue
            budget = LIVE_BUDGET_S if self.live else cap_budget_s()
            if self.live and self.workspace is not None:
                self.job = self.workspace.job(base, normal, budget_s=budget, on_cap=cached,
                                              on_done=finished, parts=list(shapes))
            else:
                def start(shapes=shapes, base=base, normal=normal, budget=budget,
                          cached=cached, finished=finished, shown=shown):
                    return section_process.build(shapes, base, normal, self.span,
                                                 budget_s=budget, on_cap=cached,
                                                 on_done=finished, shown=set(shown))

                self.job = _Deferred(start) if shown and _event_loop() else start()
            return self.job
        self._all_planes_done()
        return None

    def _fast_mesh_ready(self, name, trust=False):
        from hybriddesign.gui import section_fast
        obj = self.part_objects.get(name)
        if obj is None or not section_fast.enabled() or not section_fast.available():
            return False
        try:
            return section_fast.world_mesh(name, obj, trust) is not None
        except Exception:
            return False

    def _live_candidates(self, boxes, base, normal):
        from hybriddesign.gui import section_fast
        workspace = self.workspace.names if self.workspace is not None else ()
        until = time.perf_counter() + LIVE_CHECK_MS / 1000.0
        shapes = {}
        for name, corners in boxes.items():
            if not ops_section.straddles(corners, base, normal):
                continue
            known = section_fast.trusted_mesh(name)
            if known is None and time.perf_counter() < until:
                known = self._fast_mesh_ready(name, trust=True)
            if known or name in workspace:
                shapes[name] = None
        return shapes

    def _live_node(self, normal):
        spacing = self.hatch_spacing()
        for node in self.keeping:
            if (node.normal == tuple(normal) and node not in self.fresh
                    and abs(node.spacing_mm - spacing) < 1e-9):
                return node
        return None

    def _fast_caps(self, shapes, base, normal, show, node=None):
        from hybriddesign.gui import section_fast
        done = {}
        try:
            if not shapes or not section_fast.enabled() or not section_fast.available():
                return {}
            names = list(shapes)
            rolling = self.live and node is not None
            if rolling:
                for name in list(node.parts):
                    if name not in shapes:
                        node.remove(name)
                names.sort(key=lambda name: (name in node.parts, self.live_stamps.get(name, 0.0)))
            started = time.perf_counter()
            for number, name in enumerate(names, 1):
                obj = self.part_objects.get(name)
                if obj is None:
                    continue
                if not self.live:
                    self._cutting("Cutting the section faces: part %d of %d" % (number, len(names)))
                spent_ms = (time.perf_counter() - started) * 1000.0
                if rolling and spent_ms > LIVE_FAST_MS and done:
                    done[name] = None
                    continue
                if not self.live and spent_ms > FAST_BUDGET_MS:
                    self.totals.setdefault("fast_over_budget", []).append(name)
                    continue
                try:
                    payload = section_fast.cap(name, obj, base, normal, self.span, trust=self.live)
                    if payload is None:
                        continue
                    if rolling:
                        self.live_stamps[name] = time.monotonic()
                        if not payload["points"]:
                            node.remove(name)
                    if payload["points"]:
                        show(name, payload)
                except Exception as exc:
                    App.Console.PrintLog("[HD] section: fast cap of %s failed (%s: %s); the "
                                         "background pass caps it\n"
                                         % (name, type(exc).__name__, exc))
                    self.totals.setdefault("fast_failed", []).append(name)
                    try:
                        if node is not None:
                            node.remove(name)
                    except Exception:
                        pass
                    continue
                done[name] = payload
                if payload["points"]:
                    self.totals["caps"][name] = payload
                self.totals.setdefault("fast", []).append(name)
        except Exception as exc:
            App.Console.PrintLog("[HD] section: fast caps stopped (%s: %s); the background pass "
                                 "caps the rest\n" % (type(exc).__name__, exc))
        self.fast_caps += sum(1 for payload in done.values() if payload and payload["points"])
        return done

    def _all_planes_done(self):
        if self.keeping:
            if sum(node.count() for node in self.fresh):
                self.clear_caps(keep=self.fresh)
            else:
                self.cap_nodes = list(self.keeping) + [n for n in self.fresh if n.count()]
            self.keeping = []
        self.fresh = []
        result = dict(self.totals)
        result["requested"] = sorted(set(result["requested"]))
        result["reused"] = sorted(set(result["reused"]))
        result["wall_s"] = round(time.monotonic() - self.started_at, 3)
        result["cap_parts_shown"] = self.cap_parts()
        result["cap_nodes"] = len(self.cap_nodes)
        result["appearance"] = self.appearance()
        self.last_result = result
        self._fire_shown(result)
        if self.on_done is not None:
            self.on_done(result)
        return result

    def _cutting(self, text):
        callback = self.on_cutting
        if callback is None:
            return
        now = time.perf_counter()
        if now - self._cut_said < PROGRESS_GAP_S:
            return
        self._cut_said = now
        try:
            callback(text)
        except Exception:
            pass

    def _fire_shown(self, result):
        callback, self.on_shown = getattr(self, "on_shown", None), None
        if callback is not None:
            try:
                callback(result)
            except Exception as exc:
                App.Console.PrintLog("[HD] section: the shown caps were not reported (%s)\n" % exc)

    def material_of(self, part):
        return self.materials.get(part, hatch.DEFAULT)

    def set_material(self, part, pattern):
        if pattern not in hatch.PATTERNS:
            raise ValueError("unknown hatch pattern %r (expected one of %s)"
                             % (pattern, ", ".join(hatch.NAMES)))
        if pattern == hatch.DEFAULT:
            self.materials.pop(part, None)
        else:
            self.materials[part] = pattern
        if self.feature is not None:
            try:
                self.feature.HatchMaterials = dict(self.materials)
            except Exception as exc:
                App.Console.PrintLog("[HD] section: material not stored (%s)\n" % exc)
        if self.on and caps_enabled():
            self.build_caps()
        return pattern

    def settings(self):
        return {"axis": self.axis, "offset": float(self.offset), "flipped": self.flipped,
                "three": self.three, "caps": caps_enabled(), "manipulator": self.manipulator,
                "materials": dict(self.materials), "plane": dict(self.picked) if self.picked else None}

    def read_settings(self, settings):
        if "plane" in settings:
            plane = settings.get("plane")
            self.picked = ({"origin": tuple(float(v) for v in plane["origin"]),
                            "normal": tuple(float(v) for v in plane["normal"]), "ref": str(plane.get("ref") or "")}
                           if plane else None)
        axis = settings.get("axis")
        if axis in AXES or (axis == FACE and self.picked):
            self.axis = axis
        elif axis == FACE:
            self.axis = "X"
        self.offset = float(settings.get("offset", self.offset))
        self.flipped = bool(settings.get("flipped", self.flipped))
        self.three = bool(settings.get("three", self.three))
        self.manipulator = bool(settings.get("manipulator", self.manipulator))
        self.materials = {part: pattern for part, pattern in
                          (settings.get("materials") or {}).items()
                          if pattern in hatch.PATTERNS}
        return self.settings()

    def save_to_feature(self):
        if self.feature is None:
            return []
        from hybriddesign.ops import section_feature
        return section_feature.write_settings(self.feature, self.settings())

    def apply_caps_preference(self):
        if not self.on:
            return False
        if caps_enabled():
            return self.build_caps() is not None
        self.cancel_caps()
        self.clear_caps()
        return False

    def state(self):
        _placement, base, normal = self.plane()
        return {"on": self.on, "axis": self.axis, "offset": round(self.offset, 4),
                "plane": dict(self.picked) if self.picked else None,
                "plane_base": tuple(round(v, 6) for v in base), "plane_normal": tuple(round(v, 9) for v in normal),
                "outline_width_px": width_in_force(),
                "flipped": self.flipped, "three_planes": self.three,
                "manipulator": self.manipulator, "span": round(self.span, 3),
                "cap_parts": self.cap_parts(), "cap_nodes": len(self.cap_nodes),
                "dragging": self.dragging, "live_pass": self.live,
                "materials": dict(self.materials),
                "hatch_spacing_mm": round(self.hatch_spacing(), 3),
                "hatch_ink": hatch_ink(), "outline": outline_enabled(),
                "mm_per_pixel": round(self.mm_per_pixel(), 5),
                "caps_reused": self.reused, "cap_cache": len(self.cap_cache),
                "caps_fast": self.fast_caps,
                "clip_plane": bool(self.view.hasClippingPlane()),
                "extra_planes": len(self.extra_planes)}


_states = {}


def feature_of(view=None):
    state = _states.get(viewhook.key(viewhook.graphics_view(view))) if view is not None else None
    state = state or active_state()
    return state.feature if state is not None else None


def apply_feature(obj, visible=True):
    from hybriddesign.ops import section_feature
    state = state_for()
    if state is None:
        return False
    settings = section_feature.settings_of(obj)
    if not visible:
        if state.feature is obj and state.on:
            state.enable(False)
        return False
    if (state.on and state.feature is obj and state.settings() == settings
            and (state.job is not None or state.cap_nodes or state.pass_owed)):
        return True
    state.feature = obj
    state.measure()
    state.read_settings(settings)
    if bool(settings.get("caps", True)) != caps_enabled():
        App.ParamGet(PREF_GROUP).SetBool(PREF_CAPS, bool(settings.get("caps", True)))
    state.enable(True)
    state.update_plane()
    if caps_enabled():
        state.build_caps()
    return True


def state_for(view=None):
    if view is None:
        view = viewhook.active_view()
    if view is None:
        return None
    identity = viewhook.key(viewhook.graphics_view(view))
    found = _states.get(identity)
    if found is None or found.view is not view:
        found = SectionState(view)
        _states[identity] = found
        _watch_documents()
    return found


_release_on_change = set()
_scene_serial = [0]


def keep_scene(state):
    _release_on_change.discard(id(state))


def _release_held():
    if not _release_on_change:
        return
    held = set(_release_on_change)
    _release_on_change.clear()
    for found in list(_states.values()):
        if id(found) in held and not found.on:
            try:
                found.release_scene()
            except Exception as exc:
                App.Console.PrintLog("[HD] section: the last pass was not let go (%s)\n" % exc)


class _DocumentWatch(object):
    def slotDeletedDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        forget_document(name)

    def slotChangedObject(self, obj, prop):
        _scene_changed(obj)

    def slotCreatedObject(self, obj):
        _scene_changed(obj)

    def slotDeletedObject(self, obj):
        _scene_changed(obj)


class _ViewWatch(object):
    HD_PROPS = {"slotChangedObject": ("Visibility", "DisplayMode")}

    def slotChangedObject(self, view_object, prop):
        if prop in self.HD_PROPS["slotChangedObject"]:
            _scene_serial[0] += 1


def _scene_changed(obj):
    if _is_section_row(obj):
        return
    _scene_serial[0] += 1
    if _release_on_change:
        _release_held()


def _is_section_row(obj):
    try:
        from hybriddesign.ops import section_feature
        return bool(section_feature.is_section(obj))
    except Exception:
        return False


_watch = None


def _watch_documents():
    global _watch
    if _watch is None:
        _watch = _DocumentWatch()
        main_thread.add_app_observer(_watch)
        _watch.views = _ViewWatch()
        try:
            main_thread.add_gui_observer(_watch.views)
        except Exception as exc:
            App.Console.PrintLog("[HD] section: view changes not watched (%s)\n" % exc)
    return _watch


def _unwatch_documents():
    global _watch
    if _watch is not None:
        try:
            main_thread.remove_app_observer(_watch)
        except Exception:
            pass
        try:
            main_thread.remove_gui_observer(_watch.views)
        except Exception:
            pass
        _watch = None


def forget_document(doc_name):
    from hybriddesign.gui import section_fast
    dropped = 0
    for found in list(_states.values()):
        try:
            dropped += found.forget_document(doc_name)
        except Exception as exc:
            App.Console.PrintLog("[HD] section: %s not forgotten (%s)\n" % (doc_name, exc))
    return dropped + section_fast.forget_document(doc_name)


def states():
    return dict(_states)


def active_state():
    for found in _states.values():
        if found.on:
            return found
    return None


def toggle(view=None):
    found = state_for(view)
    if found is None:
        return None
    found.measure()
    found.enable(not found.on)
    if found.on and caps_enabled():
        found.build_caps()
    return found


def restore_all():
    from hybriddesign.gui import section_view
    return section_view.restore_all()


def stop_all():
    try:
        from hybriddesign.gui import section_view
        section_view.unwatch()
    except Exception:
        pass
    stopped = 0
    for found in list(_states.values()):
        try:
            if found.on:
                found.enable(False)
                stopped += 1
            else:
                found.cancel_caps()
                found.clear_caps()
        except Exception as exc:
            App.Console.PrintLog("[HD] section: a view was not restored (%s)\n" % exc)
    _states.clear()
    _unwatch_documents()
    try:
        from hybriddesign.gui import section_fast
        section_fast.forget()
    except Exception:
        pass
    return stopped
