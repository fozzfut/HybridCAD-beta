# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The layout grid: a grid on the ground of every 3D view while HybridDesign is active."""
from hybriddesign.gui.provider_object import provider_object, gui_document
import math
from collections import namedtuple

import FreeCAD as App
from hybriddesign import main_thread

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "LayoutGrid"
VIEW_GROUP = "User parameter:BaseApp/Preferences/View"
COMMAND = "HD_ToggleGrid"
NODE_NAME = "HD_LayoutGrid"
SKETCH_TYPE = "Sketcher::SketchObject"

MAJOR_EVERY = 5
REFERENCE_PX = 8.42
FADE_FROM = 0.8
FADE_LEVELS = 8
MARGIN_MAJORS = 6
MIN_HALF_MAJORS = 10
MAX_HALF_MINORS = 500
LABEL_MIN_PX = 64.0
LABEL_STRIDES = (1, 2, 5, 10, 20, 50, 100)
PERSPECTIVE_REACH = 4.0
LABEL_MIN_TILT = 0.35


FUSION_ON_WHITE = {
    "minor": "#EFEFEF",
    "major": "#D2D2D2",
    "border": "#7F7F7F",
    "axis_x": "#FFCACA",
    "axis_y": "#CAFFCA",
}
INK = {
    "light": {"minor": "#000000", "major": "#000000", "border": "#000000", "axis_x": "#FF0000", "axis_y": "#00FF00"},

    "dark": {"minor": "#FFFFFF", "major": "#FFFFFF", "border": "#FFFFFF", "axis_x": "#FF6B6B", "axis_y": "#4CAF50"},
}
AXIS_WIDTH = 2.0
LABEL_MIX = 0.62

Plan = namedtuple("Plan", "minor major cx cy half stride")


def step_after(step):
    exponent = math.floor(math.log10(step) + 1e-9)
    mantissa = step / 10.0 ** exponent
    return (5.0 if mantissa < 2.0 else 10.0) * 10.0 ** exponent


def _decade(mm_per_px):
    m = max(float(mm_per_px) * REFERENCE_PX, 1e-9)
    e = math.floor(math.log10(m) + 1e-12)
    r = m / 10.0 ** e
    if r >= 10.0 - 1e-9:
        e, r = e + 1, r / 10.0
    return e, r


BOUNDARY = 2.0 * (1.0 - 1e-9)


def minor_step(mm_per_px):
    e, r = _decade(mm_per_px)
    step = 5.0 * 10.0 ** e if r < BOUNDARY else 10.0 ** (e + 1)
    return float("%.12g" % step)


def step_progress(mm_per_px):
    e, r = _decade(mm_per_px)
    if r < BOUNDARY:
        return r / 2.0
    return r / 10.0


def smoothstep(edge0, edge1, x):
    if x <= edge0:
        return 0.0
    if x >= edge1:
        return 1.0
    t = (x - edge0) / (edge1 - edge0)
    return t * t * (3.0 - 2.0 * t)


def fade_level(mm_per_px, levels=FADE_LEVELS):
    return int(round((1.0 - smoothstep(FADE_FROM, 1.0, step_progress(mm_per_px))) * levels))


def label_stride(major_px):
    for stride in LABEL_STRIDES:
        if stride * major_px >= LABEL_MIN_PX:
            return stride
    return LABEL_STRIDES[-1]


def _snap(value, step):
    return float("%.12g" % (round(value / step) * step))


def compute_plan(mm_per_px, target=(0.0, 0.0), box=None, eye=None):
    minor = minor_step(mm_per_px)
    major = float("%.12g" % (minor * MAJOR_EVERY))
    xs = [0.0, target[0]]
    ys = [0.0, target[1]]
    if eye is not None:
        xs.append(eye[0])
        ys.append(eye[1])
    if box is not None:
        xs += [box[0], box[2]]
        ys += [box[1], box[3]]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    cx, cy = _snap((x0 + x1) / 2.0, major), _snap((y0 + y1) / 2.0, major)
    reach = max(x1 - cx, cx - x0, y1 - cy, cy - y0, 0.0)
    majors = max(int(math.ceil(reach / major - 1e-9)) + MARGIN_MAJORS, MIN_HALF_MAJORS)
    if majors * MAJOR_EVERY > MAX_HALF_MINORS:
        cx, cy = _snap(target[0], major), _snap(target[1], major)
        majors = MAX_HALF_MINORS // MAJOR_EVERY
    half = float("%.12g" % (majors * major))
    return Plan(minor, major, cx, cy, half, label_stride(major / mm_per_px))


def view_scale(perspective, eye, direction, height, near, viewport_px):
    ex, ey, ez = eye
    dx, dy, dz = direction
    viewport_px = max(float(viewport_px), 1.0)
    t = -ez / dz if abs(dz) > 1e-9 else None
    if not perspective:
        if t is None:
            target = (ex, ey)
        else:
            target = (ex + t * dx, ey + t * dy)
        return max(height / viewport_px, 1e-9), target
    lift = abs(ez)
    if t is None or t <= 0.0:
        distance, target = max(lift, near), (ex, ey)
    else:
        target = (ex + t * dx, ey + t * dy)
        distance = max(min(t, PERSPECTIVE_REACH * lift) if lift > 0 else t, near)
    return max(distance * height / max(near, 1e-9) / viewport_px, 1e-9), target


def _classify(k, minor, major):
    nxt = step_after(minor)
    nxt_major = nxt * MAJOR_EVERY
    value = k * minor
    if k % MAJOR_EVERY == 0:
        if _multiple(value, nxt_major):
            return "major_keep"
        return "major_drop" if _multiple(value, nxt) else "major_gone"
    return "minor_keep" if _multiple(value, nxt) else "minor_drop"


def _multiple(value, step):
    q = value / step
    return abs(q - round(q)) < 1e-6


SETS = ("minor_drop", "minor_keep", "major_gone", "major_drop", "major_keep")
FADING = ("minor_drop", "major_gone", "major_drop")


def line_sets(plan):
    out = dict((name, []) for name in SETS + ("border", "axis_x", "axis_y"))
    minor, half, cx, cy = plan.minor, plan.half, plan.cx, plan.cy
    n = int(round(half / minor))
    x0, x1, y0, y1 = cx - half, cx + half, cy - half, cy + half
    ox = int(round(cx / plan.major)) * MAJOR_EVERY
    oy = int(round(cy / plan.major)) * MAJOR_EVERY
    for i in range(-n + 1, n):
        kx, ky = ox + i, oy + i
        x, y = cx + i * minor, cy + i * minor
        if kx == 0:
            out["axis_y"].append(((0.0, y0), (0.0, y1)))
        else:
            out[_classify(kx, minor, plan.major)].append(((x, y0), (x, y1)))
        if ky == 0:
            out["axis_x"].append(((x0, 0.0), (x1, 0.0)))
        else:
            out[_classify(ky, minor, plan.major)].append(((x0, y), (x1, y)))
    out["border"] = [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]
    return out


def covers_screen(quad):
    def inside(px, py):
        sign = 0
        for i in range(4):
            ax, ay = quad[i]
            bx, by = quad[(i + 1) % 4]
            cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
            if abs(cross) < 1e-12:
                continue
            s = 1 if cross > 0 else -1
            if sign == 0:
                sign = s
            elif s != sign:
                return False
        return True
    return all(inside(x, y) for x, y in ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)))


def labels(plan, text=None):
    text = text or format_length
    memo = {}

    def once(value):
        if value not in memo:
            memo[value] = text(value)
        return memo[value]
    out = []
    step = plan.major * plan.stride
    n = int(round(plan.half / step))
    gap = plan.major * 0.35
    for i in range(-n, n + 1):
        x = plan.cx + i * step
        out.append((x, plan.cy - plan.half - gap, "center", once(x)))
        y = plan.cy + i * step
        out.append((plan.cx + plan.half + gap, y, "left", once(y)))
    return out


def format_length(value_mm):
    value_mm = 0.0 if abs(value_mm) < 1e-9 else float(value_mm)
    try:
        _text, factor, unit = App.Units.Quantity(value_mm, App.Units.Length).getUserPreferred()
        number = "%g" % float("%.6g" % (value_mm / factor))
        return number if unit == "mm" else "%s %s" % (number, unit)
    except Exception:
        return "%g" % float("%.6g" % value_mm)


_TEXT_CACHE = {"key": None, "text": {}}


def _units_key():
    key = [App.Units.getSchema()]
    decimals = getattr(App.Units, "getDecimals", None)
    if decimals is not None:
        key.append(decimals())
    try:
        key.append(tuple(App.ParamGet("User parameter:BaseApp/Preferences/Units").GetContents() or ()))
    except Exception:
        pass
    return tuple(key)


def _label_text():
    key = _units_key()
    if _TEXT_CACHE["key"] != key:
        _TEXT_CACHE["key"] = key
        _TEXT_CACHE["text"] = {}
    known = _TEXT_CACHE["text"]

    def text(value_mm):
        found = known.get(value_mm)
        if found is None:
            found = known[value_mm] = format_length(value_mm)
        return found
    return text


def _iv_string(text):
    return '"%s"' % text.replace('"', '\\"')


def label_scene_text(items):
    parts = ["#Inventor V2.1 ascii\n\nGroup {\n"]
    for x, y, justification, text in items:
        parts.append("Separator { Translation { translation %r %r 0 } Text2 { string %s justification %s } }\n"
                     % (float(x), float(y), _iv_string(text), "CENTER" if justification == "center" else "LEFT"))
    parts.append("}\n")
    return "".join(parts)


def _label_nodes(items):
    from pivy import coin
    if not items or any("\\" in text for _x, _y, _j, text in items):
        group = coin.SoGroup()
        group.ref()
        for x, y, justification, text in items:
            sep = coin.SoSeparator()
            move = coin.SoTranslation()
            move.translation = (x, y, 0.0)
            sep.addChild(move)
            txt = coin.SoText2()
            txt.string = text
            txt.justification = coin.SoText2.CENTER if justification == "center" else coin.SoText2.LEFT
            sep.addChild(txt)
            group.addChild(sep)
        return group

    data = label_scene_text(items).encode("utf-8")
    source = coin.SoInput()
    source.setBuffer(data)
    root = coin.SoDB.readAll(source)
    if root is None:
        raise RuntimeError("the grid's numbers could not be read back")
    root.ref()
    try:
        if root.getNumChildren() != 1:
            raise RuntimeError("the grid's numbers could not be read back")
        group = root.getChild(0)
        group.ref()
    finally:
        root.unref()
    return group


def _rgb01(colour):
    return tuple(int(colour[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


def _hex(rgb):
    return "#%02X%02X%02X" % tuple(int(round(max(0.0, min(1.0, c)) * 255)) for c in rgb)


def blend(ink, background, alpha):
    a, b = _rgb01(ink), _rgb01(background)
    return _hex([y + (x - y) * alpha for x, y in zip(a, b)])


def alpha_for(ink, background, contrast_target):
    from hybriddesign.gui import theme
    low, high = 0.0, 1.0
    if theme.contrast(blend(ink, background, high), background) < contrast_target:
        return 0.95
    for _step in range(30):
        middle = (low + high) / 2.0
        if theme.contrast(blend(ink, background, middle), background) < contrast_target:
            low = middle
        else:
            high = middle
    return max(0.02, min(0.95, high))


def unpack_colour(value):
    value = int(value) & 0xFFFFFFFF
    return "#%02X%02X%02X" % ((value >> 24) & 255, (value >> 16) & 255, (value >> 8) & 255)


def background_colour(group=None):
    from hybriddesign.gui import theme
    grp = group or App.ParamGet(VIEW_GROUP)
    if grp.GetBool("Simple", False) or not (grp.GetBool("Gradient", False) or grp.GetBool("RadialGradient", False)):
        return unpack_colour(grp.GetUnsigned("BackgroundColor", 0xFFFFFFFF))
    top = unpack_colour(grp.GetUnsigned("BackgroundColor2", 0x333366FF))
    bottom = unpack_colour(grp.GetUnsigned("BackgroundColor3", 0x9999CCFF))
    if grp.GetBool("UseBackgroundColorMid", False):
        return unpack_colour(grp.GetUnsigned("BackgroundColor4", 0x9999CCFF))
    return theme.mix(top, bottom, 0.5)


def palette(background):
    from hybriddesign.gui import theme
    dark = theme.contrast("#FFFFFF", background) > theme.contrast("#000000", background)
    inks = INK["dark" if dark else "light"]
    out = {}
    for role, seen in FUSION_ON_WHITE.items():
        target = theme.contrast(seen, "#FFFFFF")
        out[role] = (inks[role], alpha_for(inks[role], background, target))
    if dark:
        shared = max(out["axis_x"][1], out["axis_y"][1])
        out["axis_x"] = (out["axis_x"][0], shared)
        out["axis_y"] = (out["axis_y"][0], shared)
    ink, alpha = out["border"]
    out["label"] = (theme.mix(background, ink, LABEL_MIX), 1.0)
    out["dark"] = dark
    return out


def set_alphas(pal, level, levels=FADE_LEVELS):
    f = float(level) / levels
    minor, major = pal["minor"][1], pal["major"][1]
    return {"minor_drop": minor * f, "minor_keep": minor, "major_gone": major * f,
            "major_drop": minor + (major - minor) * f, "major_keep": major}


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


_GL_TYPE = None


class GridView(object):
    def __init__(self, doc_name, colours):
        from pivy import coin
        global _GL_TYPE
        if _GL_TYPE is None:
            _GL_TYPE = coin.SoGLRenderAction.getClassTypeId()
        self.doc_name = doc_name
        self.box = None
        self.plan = None
        self.fade = None
        self.frames = 0
        self.rebuilds = 0
        self.error = None
        self.frozen = False
        self.deferred = None
        self.label_plan = None
        self.colours = colours

        kind = coin.SoType.fromName("SoSkipBoundingGroup")
        node = None if kind.isBad() else kind.createInstance()
        if node is None:
            node = coin.SoGroup()
        node.setName(NODE_NAME)
        self.node = node
        root = coin.SoSeparator()
        root.renderCaching = coin.SoSeparator.OFF
        root.boundingBoxCaching = coin.SoSeparator.OFF
        node.addChild(root)
        self.body = root
        callback = coin.SoCallback()
        callback.setCallback(self._on_render)
        self.callback = callback
        root.addChild(callback)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(pick)
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        root.addChild(light)
        depth = coin.SoDepthBuffer()
        depth.test = True
        depth.write = False
        depth.function = coin.SoDepthBuffer.LEQUAL
        root.addChild(depth)
        style = coin.SoDrawStyle()
        style.lineWidth = 1.0
        root.addChild(style)
        self.visible = coin.SoSwitch()
        self.visible.whichChild = coin.SO_SWITCH_ALL
        root.addChild(self.visible)
        self.lines = {}
        self.line_fields = {}
        self.materials = {}
        self.fade_switches = {}
        for name in SETS + ("border", "axis_x", "axis_y"):
            sep = coin.SoSeparator()
            if name in FADING:
                switch = coin.SoSwitch()
                mats = []
                for _level in range(FADE_LEVELS + 1):
                    mat = coin.SoMaterial()
                    switch.addChild(mat)
                    mats.append(mat)
                switch.whichChild = FADE_LEVELS
                self.fade_switches[name] = switch
                self.materials[name] = mats
                sep.addChild(switch)
            else:
                mat = coin.SoMaterial()
                self.materials[name] = [mat]
                sep.addChild(mat)
            if name.startswith("axis"):
                width = coin.SoDrawStyle()
                width.lineWidth = AXIS_WIDTH
                sep.addChild(width)
            vp = coin.SoVertexProperty()
            line = coin.SoLineSet()
            line.vertexProperty = vp
            line.numVertices.setNum(0)
            sep.addChild(line)
            self.lines[name] = (line, vp)
            self.line_fields[name] = (line.numVertices, vp.vertex)
            self.visible.addChild(sep)
        self.label_switch = coin.SoSwitch()
        self.label_switch.whichChild = coin.SO_SWITCH_ALL
        self.label_root = coin.SoSeparator()
        self.label_switch.addChild(self.label_root)
        self.label_material = coin.SoMaterial()
        self.label_root.addChild(self.label_material)
        font = coin.SoFont()
        font.name = "Arial"
        font.size = 11.0
        self.label_root.addChild(font)
        self.label_group = coin.SoGroup()
        self.label_root.addChild(self.label_group)
        self.visible.addChild(self.label_switch)
        self.apply_colours(colours)

    def apply_colours(self, colours):
        from pivy import coin
        self.colours = colours
        for name in ("border", "axis_x", "axis_y"):
            ink, alpha = colours[name]
            mat = self.materials[name][0]
            mat.diffuseColor = coin.SbColor(*_rgb01(ink))
            mat.transparency = 1.0 - alpha
        for name in ("minor_keep", "major_keep"):
            role = name.split("_")[0]
            ink, _alpha = colours[role]
            mat = self.materials[name][0]
            mat.diffuseColor = coin.SbColor(*_rgb01(ink))
            mat.transparency = 1.0 - set_alphas(colours, FADE_LEVELS)[name]
        for name in FADING:
            role = name.split("_")[0]
            ink, _alpha = colours[role]
            for level, mat in enumerate(self.materials[name]):
                mat.diffuseColor = coin.SbColor(*_rgb01(ink))
                mat.transparency = 1.0 - set_alphas(colours, level)[name]
        label, _opaque = colours["label"]
        self.label_material.diffuseColor = coin.SbColor(*_rgb01(label))
        self.label_material.transparency = 0.0

    def needs_rebuild(self, plan):
        have = self.plan
        if have is None:
            return True
        if plan.minor != have.minor or plan.major != have.major:
            return True
        inner = plan.half - MARGIN_MAJORS * plan.major
        return not (plan.cx - inner >= have.cx - have.half and plan.cx + inner <= have.cx + have.half
                    and plan.cy - inner >= have.cy - have.half and plan.cy + inner <= have.cy + have.half)

    def set_frozen(self, frozen):
        frozen = bool(frozen)
        if frozen == self.frozen:
            return False
        self.frozen = frozen
        if not frozen and self.deferred is not None:
            self.node.touch()
        return True

    def set_shown(self, shown):
        from pivy import coin
        want = coin.SO_SWITCH_ALL if shown else coin.SO_SWITCH_NONE
        if self.visible.whichChild.getValue() != want:
            self.visible.whichChild = want

    def shown(self):
        from pivy import coin
        return self.visible.whichChild.getValue() == coin.SO_SWITCH_ALL

    def set_box(self, box):
        if box != self.box:
            self.box = box
            self.plan = None
            self.node.touch()

    def rebuild(self, plan, numbers=True):
        sets = line_sets(plan)
        for name, segments in sets.items():
            counts, vertices = self.line_fields[name]
            points = []
            for (a, b) in segments:
                points.append((a[0], a[1], 0.0))
                points.append((b[0], b[1], 0.0))
            vertices.setNum(len(points))
            if points:
                vertices.setValues(0, len(points), points)
            counts.setNum(len(segments))
            if segments:
                counts.setValues(0, len(segments), [2] * len(segments))
        if numbers:
            self._build_labels(plan)
        self.plan = plan
        self.rebuilds += 1

    def _build_labels(self, plan):
        group = _label_nodes(labels(plan, _label_text()))
        self.label_root.replaceChild(self.label_group, group)
        group.unrefNoDelete()
        self.label_group = group
        self.label_plan = plan

    def update(self, mm_per_px, target, eye=None, tilt=1.0, project=None):
        from pivy import coin
        plan = compute_plan(mm_per_px, target, self.box, eye)

        show = abs(tilt) >= LABEL_MIN_TILT
        if show and project is not None:
            h, cx, cy = plan.half, plan.cx, plan.cy
            show = not covers_screen([project(cx - h, cy - h), project(cx + h, cy - h),
                                      project(cx + h, cy + h), project(cx - h, cy + h)])
        if plan != self.plan:
            if self.frozen and not self.needs_rebuild(plan):
                self.deferred = plan
            else:
                self.rebuild(plan, numbers=show)
                self.deferred = None
        if show and self.label_plan != self.plan:
            self._build_labels(self.plan)
        level = fade_level(mm_per_px)
        if level != self.fade:
            self.fade = level
            for switch in self.fade_switches.values():
                _quietly(switch, level)
        numbers = coin.SO_SWITCH_ALL if show else coin.SO_SWITCH_NONE
        if self.label_switch.whichChild.getValue() != numbers:
            _quietly(self.label_switch, numbers)
        return plan

    def _on_render(self, _userdata, action):
        if not action.isOfType(_GL_TYPE):
            return
        try:
            gl = action
            if not hasattr(gl, "isRenderingTranspPaths"):
                from pivy import coin
                gl = coin.cast(action, "SoGLRenderAction")
            if gl.isRenderingDelayedPaths() or gl.isRenderingTranspPaths():
                return
        except Exception:
            pass
        if not self.shown():
            return
        try:
            from pivy import coin
            state = action.getState()
            volume = coin.SoViewVolumeElement.get(state)
            region = coin.SoViewportRegionElement.get(state)
            perspective = volume.getProjectionType() == coin.SbViewVolume.PERSPECTIVE
            eye = volume.getProjectionPoint().getValue()
            direction = volume.getProjectionDirection().getValue()
            mm_per_px, target = view_scale(perspective, eye, direction, volume.getHeight(),
                                           volume.getNearDist(), region.getViewportSizePixels()[1])
            project = None
            if not perspective:
                def project(x, y, volume=volume):
                    screen = volume.projectToScreen(coin.SbVec3f(x, y, 0.0)).getValue()
                    return (screen[0], screen[1])
            self.update(mm_per_px, target, (eye[0], eye[1]) if perspective else None, direction[2], project)
            self.frames += 1
        except Exception as exc:
            if self.error is None:
                self.error = str(exc)
                App.Console.PrintLog("[HD] layout grid not updated: %s\n" % exc)


def _quietly(switch, value):
    switch.enableNotify(False)
    try:
        switch.whichChild = value
    finally:
        switch.enableNotify(True)


_instances = {}
_active = False
_colours = None
_app_observer = None
_gui_observer = None
_pref_observer = None
_mdi = None
_editing = set()
_parked = {}
_saving = {}
_pending = {"attach": False, "boxes": False}
_dirty_boxes = set()


def _gui():
    import FreeCADGui as Gui
    return Gui


def views(document_names=None):
    Gui = _gui()
    out = []
    for name in list(App.listDocuments()) if document_names is None else document_names:
        try:
            gdoc = gui_document(name)
            found = gdoc.mdiViewsOfType("Gui::View3DInventor") if gdoc is not None else []
        except Exception:
            continue
        for view in found:
            out.append((name, view))
    return out


def _render_root(view):
    return view.getViewer().getSoRenderManager().getSceneGraph()


def _key(node):
    return int(node.this)


def _grid_children(root):
    return [root.getChild(i) for i in range(root.getNumChildren())
            if root.getChild(i).getName().getString() == NODE_NAME]


def colours():
    global _colours
    if _colours is None:
        _colours = palette(background_colour())
    return _colours


def attach_all():
    if not _active or not enabled():
        return 0
    attached = 0
    live = set()
    for doc_name, view in views():
        try:
            root = _render_root(view)
        except Exception as exc:
            App.Console.PrintLog("[HD] layout grid: a view without a render root (%s)\n" % exc)
            continue
        key = _key(root)
        live.add(key)
        inst = _instances.get(key)
        if inst is not None and root.findChild(inst.node) >= 0:
            continue
        for stray in _grid_children(root):
            root.removeChild(stray)
        inst = GridView(doc_name, colours())
        root.addChild(inst.node)
        _instances[key] = inst
        attached += 1
        inst.set_box(_model_box(view))
        inst.set_shown(doc_name not in _editing)
    for key in [k for k in _instances if k not in live]:
        _instances.pop(key, None)
    return attached


def detach_all():
    removed = 0
    for _doc_name, view in views():
        try:
            root = _render_root(view)
        except Exception:
            continue
        for node in _grid_children(root):
            root.removeChild(node)
            removed += 1
    _instances.clear()
    return removed


def instances():
    return dict(_instances)


def freeze_all(frozen):
    changed = 0
    for inst in list(_instances.values()):
        try:
            if inst.set_frozen(frozen):
                changed += 1
        except Exception:
            pass
    return changed


def _model_box(view):
    try:
        from pivy import coin
        viewer = view.getViewer()
        action = coin.SoGetBoundingBoxAction(viewer.getSoRenderManager().getViewportRegion())
        action.apply(view.getSceneGraph())
        box = action.getBoundingBox()
        if box.isEmpty():
            return None
        lo, hi = box.getMin().getValue(), box.getMax().getValue()
        if not all(math.isfinite(v) for v in lo + hi) or max(abs(v) for v in lo + hi) > 1e9:
            return None
        return (lo[0], lo[1], hi[0], hi[1])
    except Exception as exc:
        App.Console.PrintLog("[HD] layout grid: model box not read (%s)\n" % exc)
        return None


def refresh_boxes(document_names=None):
    _pending["boxes"] = False
    for doc_name, view in views(document_names):
        try:
            inst = _instances.get(_key(_render_root(view)))
        except Exception:
            continue
        if inst is not None:
            inst.set_box(_model_box(view))


def _box_documents(changed):
    if None in changed:
        return None
    affected = set()
    for name in {inst.doc_name for inst in _instances.values()}:
        if name in changed:
            affected.add(name)
            continue
        try:
            doc = App.getDocument(name)
            if any(source.Name in changed for source in doc.getDependentDocuments(False)):
                affected.add(name)
        except Exception:
            return None
    return affected


def _refresh_dirty_boxes():
    changed = set(_dirty_boxes)
    _dirty_boxes.clear()
    if changed and _active and enabled():
        refresh_boxes(_box_documents(changed))


def _queue_boxes(doc_name):
    if not _active or not _instances:
        return
    _dirty_boxes.add(doc_name)
    _later("boxes", _refresh_dirty_boxes, 50)


def refresh_colours():
    global _colours
    _colours = palette(background_colour())
    for inst in _instances.values():
        try:
            inst.apply_colours(_colours)
        except Exception as exc:
            App.Console.PrintLog("[HD] layout grid colours not applied (%s)\n" % exc)
    return len(_instances)


def _later(what, callback, delay=0):
    if _pending.get(what):
        return
    _pending[what] = True

    def run():
        _pending[what] = False
        try:
            callback()
        except Exception as exc:
            App.Console.PrintLog("[HD] layout grid %s failed (%s)\n" % (what, exc))
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(delay, run)
    except Exception:
        run()


def _quiet_set(vobj, prop, value):
    had = "NoModify" in vobj.getPropertyStatus(prop)
    if not had:
        vobj.setPropertyStatus(prop, "NoModify")
    try:
        setattr(vobj, prop, value)
    finally:
        if not had:
            vobj.setPropertyStatus(prop, "-NoModify")


def _sketch_props(vobj):
    return all(hasattr(vobj, p) for p in ("ShowGrid", "GridAuto"))


def park_sketch(obj):
    try:
        if obj is None or obj.TypeId != SKETCH_TYPE or obj.ViewObject is None or not _sketch_props(obj.ViewObject):
            return False
        key = (obj.Document.Name, obj.Name)
        vobj = obj.ViewObject
        if key not in _parked:
            _parked[key] = (bool(vobj.ShowGrid), bool(vobj.GridAuto))
        if not vobj.ShowGrid:
            _quiet_set(vobj, "ShowGrid", True)
        if not vobj.GridAuto:
            _quiet_set(vobj, "GridAuto", True)
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch grid not shown (%s)\n" % exc)
        return False


def unpark_sketch(doc_name, sketch_name):
    values = _parked.pop((doc_name, sketch_name), None)
    if values is None:
        return False
    try:
        doc = App.getDocument(doc_name) if doc_name in App.listDocuments() else None
        obj = doc.getObject(sketch_name) if doc is not None else None
        vobj = obj.ViewObject if obj is not None else None
        if vobj is not None and _sketch_props(vobj):
            show, auto = values
            if bool(vobj.ShowGrid) != show:
                _quiet_set(vobj, "ShowGrid", show)
            if bool(vobj.GridAuto) != auto:
                _quiet_set(vobj, "GridAuto", auto)
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch grid not given back (%s)\n" % exc)
    return True


def unpark_all():
    return [key for key in list(_parked) if unpark_sketch(*key)]


def parked():
    return dict(_parked)


def _show_doc(doc_name, shown):
    for inst in _instances.values():
        if inst.doc_name == doc_name:
            inst.set_shown(shown)


def entered_edit(obj):
    if obj is None or getattr(obj, "TypeId", None) != SKETCH_TYPE:
        return False
    doc_name = obj.Document.Name
    _editing.add(doc_name)
    _show_doc(doc_name, False)
    if enabled():
        park_sketch(obj)
    return True


def left_edit(obj):
    if obj is None or getattr(obj, "TypeId", None) != SKETCH_TYPE:
        return False
    doc_name = obj.Document.Name
    _editing.discard(doc_name)
    unpark_sketch(doc_name, obj.Name)
    _show_doc(doc_name, True)
    return True


def _scan_edits():
    Gui = _gui()
    for name in list(App.listDocuments()):
        try:
            gdoc = gui_document(name)
            vobj = gdoc.getInEdit() if gdoc is not None else None
            obj = provider_object(vobj) if vobj is not None else None
        except Exception as exc:
            App.Console.PrintLog("[HD] layout grid: existing edit not handled (%s)\n" % exc)
            continue
        if obj is not None and obj.TypeId == SKETCH_TYPE:
            entered_edit(obj)


class _GuiObserver(object):
    def slotInEdit(self, vobj):
        try:
            entered_edit(provider_object(vobj))
        except Exception as exc:
            App.Console.PrintLog("[HD] layout grid: edit start not handled (%s)\n" % exc)

    def slotResetEdit(self, vobj):
        try:
            left_edit(provider_object(vobj))
        except Exception as exc:
            App.Console.PrintLog("[HD] layout grid: edit end not handled (%s)\n" % exc)


class _AppObserver(object):
    HD_COPY_SLOTS = {"slotChangedObject": ("Visibility", "Placement")}

    def slotCreatedDocument(self, doc):
        _later("attach", attach_all)

    def slotDeletedDocument(self, doc):
        name = doc.Name
        _dirty_boxes.discard(name)

        _queue_boxes(None)
        _editing.discard(name)
        for key in [k for k in _parked if k[0] == name]:
            _parked.pop(key, None)
        _later("attach", attach_all)

    def slotRecomputedDocument(self, doc):
        _queue_boxes(doc.Name)

    def slotChangedObject(self, obj, prop):
        if prop in ("Visibility", "Placement"):
            _queue_boxes(obj.Document.Name)

    def slotDeletedObject(self, obj):
        _queue_boxes(obj.Document.Name)

    def slotStartSaveDocument(self, doc, label):
        name = doc.Name
        swapped = []
        for (doc_name, sketch_name), (show, auto) in list(_parked.items()):
            if doc_name != name:
                continue
            obj = doc.getObject(sketch_name)
            vobj = obj.ViewObject if obj is not None else None
            if vobj is None:
                continue
            try:
                if bool(vobj.ShowGrid) != show:
                    _quiet_set(vobj, "ShowGrid", show)
                if bool(vobj.GridAuto) != auto:
                    _quiet_set(vobj, "GridAuto", auto)
                swapped.append(sketch_name)
            except Exception as exc:
                App.Console.PrintLog("[HD] sketch grid not handed back for the save (%s)\n" % exc)
        _saving[name] = swapped

    def slotFinishSaveDocument(self, doc, label):
        for sketch_name in _saving.pop(doc.Name, []):
            obj = doc.getObject(sketch_name)
            if obj is not None and (doc.Name, sketch_name) in _parked:
                vobj = obj.ViewObject
                try:
                    _quiet_set(vobj, "ShowGrid", True)
                    _quiet_set(vobj, "GridAuto", True)
                except Exception as exc:
                    App.Console.PrintLog("[HD] sketch grid not shown again after the save (%s)\n" % exc)


class _PrefObserver(object):
    def onChange(self, grp, name):
        if name == PREF:
            _later("pref", apply_preference)


def apply_preference():
    on = enabled()
    if _active:
        if on:
            attach_all()
            for doc_name in list(_editing):
                _show_doc(doc_name, False)
            _scan_park()
        else:
            detach_all()
            unpark_all()
    sync_command()
    return on


def _scan_park():
    Gui = _gui()
    for name in list(_editing):
        try:
            gdoc = gui_document(name)
            vobj = gdoc.getInEdit() if gdoc is not None else None
            if vobj is not None:
                park_sketch(provider_object(vobj))
        except Exception as exc:
            App.Console.PrintLog("[HD] layout grid: parked edit not handled (%s)\n" % exc)


def set_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    return apply_preference()


def toggle():
    return set_enabled(not enabled())


def sync_command():
    try:
        Gui = _gui()
        command = Gui.Command.get(COMMAND)
        for action in (command.getAction() if command is not None else []):
            if action.isCheckable() and action.isChecked() != enabled():
                action.setChecked(enabled())
    except Exception as exc:
        App.Console.PrintLog("[HD] Layout Grid check mark not synced (%s)\n" % exc)


def _mdi_area():
    try:
        from PySide import QtWidgets
        return _gui().getMainWindow().findChild(QtWidgets.QMdiArea)
    except Exception:
        return None


def _on_subwindow(*_args):
    _later("attach", attach_all)


def start():
    global _active, _app_observer, _gui_observer, _pref_observer, _mdi
    _active = True
    Gui = _gui()
    if _app_observer is None:
        _app_observer = _AppObserver()
        main_thread.add_app_observer(_app_observer)
    if _gui_observer is None:
        _gui_observer = _GuiObserver()
        main_thread.add_gui_observer(_gui_observer)
    if _pref_observer is None:
        grp = App.ParamGet(PREF_GROUP)
        observer = _PrefObserver()
        grp.Attach(observer)
        _pref_observer = (grp, observer)
    if _mdi is None:
        area = _mdi_area()
        if area is not None:
            area.subWindowActivated.connect(_on_subwindow)
            _mdi = area
    refresh_colours()
    attached = attach_all()
    _scan_edits()
    sync_command()
    return attached


def stop():
    global _active, _app_observer, _gui_observer, _pref_observer, _mdi
    _active = False
    removed = 0
    try:
        removed = detach_all()
    except Exception as exc:
        App.Console.PrintLog("[HD] layout grids not removed (%s)\n" % exc)
    unpark_all()
    _editing.clear()
    _saving.clear()
    _dirty_boxes.clear()
    Gui = _gui()
    if _app_observer is not None:
        try:
            main_thread.remove_app_observer(_app_observer)
        except Exception:
            pass
        _app_observer = None
    if _gui_observer is not None:
        try:
            main_thread.remove_gui_observer(_gui_observer)
        except Exception:
            pass
        _gui_observer = None
    if _pref_observer is not None:
        grp, observer = _pref_observer
        try:
            grp.Detach(observer)
        except Exception:
            pass
        _pref_observer = None
    if _mdi is not None:
        try:
            _mdi.subWindowActivated.disconnect(_on_subwindow)
        except (RuntimeError, TypeError):
            pass
        _mdi = None
    return removed


def active():
    return _active
