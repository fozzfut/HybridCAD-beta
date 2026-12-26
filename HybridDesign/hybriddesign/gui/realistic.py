# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Realistic display: physically based shading, a studio environment, tone mapping, a soft background, faint tangent edges and configurable anti-aliasing - or the classic picture, exactly as FreeCAD draws it."""
import os
import time

import FreeCAD as App
from hybriddesign import main_thread
from hybriddesign.gui import held_nodes
from hybriddesign.ops import pbr

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
VIEW_PARAM = "User parameter:BaseApp/Preferences/View"
KEY_TANGENT = "TangentEdges"
LOOKS = ("Realistic", "Classic")
DEFAULT_LOOK = "Classic"
DEFAULT_TANGENT = "Faint"
ENV = "HD_DISPLAY_LOOK"
COMMAND = "HD_ToggleRealistic"

MAT_NAME = "HDPbrMaterial"
EDGE_STYLE_NAME = "HDPbrEdgeStyle"
EDGE_BIND_NAME = "HDPbrEdgeBind"
EDGE_MAT_NAME = "HDPbrEdgeMaterial"
POINT_STYLE_NAME = "HDPbrPointStyle"
POINT_MAT_NAME = "HDPbrPointMaterial"
BLEND_NAME = "HDPbrBlend"
BIND_NAME = "HDPbrBind"
UNBIND_NAME = "HDPbrUnbind"
ALPHA_NAME = "HDPbrAlphaTest"
OUR_NAMES = (MAT_NAME, EDGE_STYLE_NAME, EDGE_BIND_NAME, EDGE_MAT_NAME, POINT_STYLE_NAME, POINT_MAT_NAME, BLEND_NAME,
             BIND_NAME, UNBIND_NAME, ALPHA_NAME)

SLICE_MS = 8.0
TICK_MS = 15
REDRAW_MS = 250


AA_ENUM = {0: 0, 2: 2, 4: 3, 8: 4, 6: 5}
AA_SAMPLES = {v: k for k, v in AA_ENUM.items()}
AA_LEVELS = (0, 2, 4, 8)


AA_COST_MS = {0: (0.0, 0.0), 2: (0.0, 6.0), 4: (0.0, 11.0), 8: (0.0, 23.0)}

_on = None
_docs = set()
_scope = set()
_glsl = [None]
_views_seen = set()
_decor = {}
_queue = []
OPENING_RETRY_MS = 100
_queued = set()

_class_cache = {}
_timer = [None]
_hooks = {}
_debug = set(f for f in os.environ.get("HD_PBR_DEBUG", "").split(",") if f)
_stats = {"decorated": 0, "classified": 0, "classify_s": 0.0, "edges": 0, "smooth": 0, "mismatch": 0,
          "turns": 0, "turn_max_ms": 0.0, "mismatches": []}


def look():
    forced = os.environ.get(ENV, "")
    return forced if forced in LOOKS else DEFAULT_LOOK


def enabled(doc=None):
    if look() == "Realistic":
        return True
    doc = App.ActiveDocument if doc is None else doc
    return doc is not None and doc.Name in _docs


def _reach():
    _scope.clear()
    for name in list(_docs):
        doc = App.listDocuments().get(name)
        if doc is None:
            _docs.discard(name)
            continue
        _scope.add(name)
        try:
            _scope.update(d.Name for d in doc.getDependentDocuments(False))
        except Exception as exc:
            App.Console.PrintLog("[HD] realistic display: the files %s shows were not read (%s)\n" % (name, exc))


def _covered(name):
    return name in _scope or look() == "Realistic"


def tangent_edges():
    value = App.ParamGet(PARAM).GetString(KEY_TANGENT, DEFAULT_TANGENT)
    return value if value in pbr.TANGENT_EDGES else DEFAULT_TANGENT


def set_enabled(on):
    os.environ.pop(ENV, None)
    doc = App.ActiveDocument
    if doc is None:
        return False
    (_docs.add if on else _docs.discard)(doc.Name)
    apply()
    sync_command()
    return enabled(doc)


def set_tangent_edges(mode):
    if mode not in pbr.TANGENT_EDGES:
        raise ValueError("tangent edges: one of %s" % (pbr.TANGENT_EDGES,))
    App.ParamGet(PARAM).SetString(KEY_TANGENT, mode)
    _restyle_edges()
    return mode


def _restyle_edges():
    if _on:
        for d in list(_decor.values()):
            d.style_edges()
        _redraw()


def antialiasing():
    return AA_SAMPLES.get(App.ParamGet(VIEW_PARAM).GetInt("AntiAliasing", 0), 0)


def set_antialiasing(samples, apply_now=True):
    samples = int(samples)
    if samples not in AA_ENUM:
        raise ValueError("anti-aliasing: one of %s samples" % sorted(AA_ENUM))
    App.ParamGet(VIEW_PARAM).SetInt("AntiAliasing", AA_ENUM[samples])
    return apply_antialiasing() if apply_now else 0


def max_samples():
    try:
        view = _views()[0]
        gl = _gl_widget(view)
        gl.makeCurrent()
        f = gl.context().functions()
        import ctypes
        value = (ctypes.c_int * 1)()
        f.glGetIntegerv(0x8D57, value)
        return int(value[0])
    except Exception:
        return 0


def _gui():
    import FreeCADGui as Gui
    return Gui


def _views(worn=False):
    from hybriddesign.gui import viewhook
    out = []
    try:
        for name, gdoc in viewhook.gui_documents():
            if worn and not (name in _docs or look() == "Realistic"):
                continue
            for v in gdoc.mdiViewsOfType("Gui::View3DInventor"):
                if v not in out:
                    out.append(v)
    except Exception:
        pass
    return out


def _gl_widget(view):
    import shiboken6
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    vp = view.graphicsView().viewport()
    if isinstance(vp, QOpenGLWidget):
        return vp
    ptr = shiboken6.getCppPointer(vp)[0]
    try:
        shiboken6.invalidate(vp)
    except Exception:
        pass
    del vp
    return shiboken6.wrapInstance(ptr, QOpenGLWidget)


def glsl_available(view=None):
    return _glsl[0] is not False


_gl = {}
_pass = [None]
_glsl_logged = [False]


def _pass_colours():
    if _pass[0] is None:
        g = App.ParamGet(VIEW_PARAM)
        _pass[0] = (_unpack(g.GetUnsigned("HighlightColor", 3789624575)),
                    _unpack(g.GetUnsigned("SelectionColor", 481107199)))
    return _pass[0]


def _program_for(ctx):
    import shiboken6
    group = ctx.shareGroup()
    key = shiboken6.getCppPointer(group)[0]
    entry = _gl.get(key)
    if entry is not None:
        return entry
    entry = [None, 0, -1, -1]
    _gl[key] = entry
    try:
        from PySide6.QtCore import Qt
        group.destroyed.connect(lambda *_args, key=key: _group_gone(key), Qt.DirectConnection)
    except Exception as exc:
        App.Console.PrintLog("[HD] realistic display: the end of a share group is not watched (%s)\n" % exc)
    try:
        from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram
        if not QOpenGLShaderProgram.hasOpenGLShaderPrograms(ctx):
            raise RuntimeError("no GLSL in this OpenGL context")
        prog = QOpenGLShaderProgram()
        ok = prog.addShaderFromSourceCode(QOpenGLShader.Vertex, pbr.VERTEX)
        ok = ok and prog.addShaderFromSourceCode(QOpenGLShader.Fragment, _fragment_source())
        ok = ok and prog.link()
        if not ok:
            raise RuntimeError(prog.log()[:500])
        entry[0] = prog
        entry[1] = int(prog.programId())
        entry[2] = prog.uniformLocation("hdPassA")
        entry[3] = prog.uniformLocation("hdPassB")

        entry.append(-1)
        _set_pass_uniforms(entry)
        _glsl[0] = True
    except Exception as exc:
        entry[0] = None
        _glsl[0] = False
        if not _glsl_logged[0]:
            _glsl_logged[0] = True
            App.Console.PrintLog("[HD] realistic display: no shading program in this OpenGL context, the classic "
                                 "look stays (%s)\n" % exc)
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, lambda: apply())
    return entry


def _group_gone(key):
    _gl.pop(key, None)
    _fast["ctx"] = None
    _fast["use"] = None
    _fast["prog"] = 0


_fast = {"ctx": None, "use": None, "prog": 0, "rtype": None, "cast": None, "lazy": None, "calls": 0, "version": -1}
_pass_version = [0]


def _render_action(action):
    f = _fast
    if f["rtype"] is None:
        from pivy import coin
        f["rtype"] = coin.SoGLRenderAction.getClassTypeId()
        f["cast"] = coin.cast
        f["lazy"] = coin.SoLazyElement
    if not action.isOfType(f["rtype"]):
        return None
    return f["cast"](action, "SoGLRenderAction")


def _current():
    from PySide6.QtGui import QOpenGLContext
    ctx = QOpenGLContext.currentContext()
    f = _fast
    if ctx is None:
        return None, 0
    if ctx is not f["ctx"] or f["version"] != _pass_version[0]:
        entry = _program_for(ctx)
        f["ctx"] = ctx
        f["use"] = ctx.functions().glUseProgram
        f["prog"] = entry[1] if entry[0] is not None else 0
        f["version"] = _pass_version[0]
        if entry[0] is not None and len(entry) > 4 and entry[4] != _pass_version[0]:
            _set_pass_uniforms(entry)
    return f["use"], f["prog"]


def _set_pass_uniforms(entry):
    a, b = _pass_colours()
    prog = entry[0]
    prog.bind()
    if entry[2] >= 0:
        prog.setUniformValue(entry[2], a[0], a[1], a[2])
    if entry[3] >= 0:
        prog.setUniformValue(entry[3], b[0], b[1], b[2])
    prog.release()
    entry[4] = _pass_version[0]


def _bind(_data, action):
    if not _on:
        return
    ra = _render_action(action)
    if ra is None or ra.isRenderingDelayedPaths() or ra.isRenderingTranspPaths():
        return
    _fast["calls"] += 1
    try:
        if _fast["lazy"].getLightModel(action.getState()) == 0:
            return
        use, prog = _current()
        if prog:
            use(prog)
    except Exception as exc:
        _stats["bind_errors"] = _stats.get("bind_errors", 0) + 1
        if _stats["bind_errors"] == 1:
            App.Console.PrintLog("[HD] realistic display: bind failed (%s)\n" % exc)


def _unbind(_data, action):
    if _render_action(action) is None:
        return
    _fast["calls"] += 1
    try:
        use, prog = _current()
        if use is not None:
            use(0)
    except Exception:
        pass


def _callback_node(fn, name):
    from pivy import coin
    node = coin.SoCallback()
    node.setName(name)
    node.setCallback(fn)
    return node


def make_program():
    return pbr.VERTEX, _fragment_source()


_fragment = [None]


def _fragment_source():
    if _fragment[0] is None:
        _fragment[0] = pbr.fragment_source()
    return _fragment[0]


def attach_view(view):
    _background(view, True)
    return True


def detach_view(view):
    _background(view, False)


def _unpack(value):
    return (((value >> 24) & 0xFF) / 255.0, ((value >> 16) & 0xFF) / 255.0, ((value >> 8) & 0xFF) / 255.0)


def classic_background():
    g = App.ParamGet(VIEW_PARAM)
    mode = "LINEAR" if g.GetBool("Gradient", True) else ("RADIAL" if g.GetBool("RadialGradient", False) else "NONE")
    flat = _unpack(g.GetUnsigned("BackgroundColor", 3940932863))
    top = _unpack(g.GetUnsigned("BackgroundColor2", 859006463))
    bottom = _unpack(g.GetUnsigned("BackgroundColor3", 2880160255))
    mid = _unpack(g.GetUnsigned("BackgroundColor4", 1869583359)) if g.GetBool("UseBackgroundColorMid", False) else None
    return mode, flat, top, bottom, mid


def realistic_background():
    mode, flat, top, bottom, mid = classic_background()
    if mode == "NONE":
        base = flat
    else:
        base = tuple(0.5 * (a + b) for a, b in zip(top, bottom)) if mid is None else mid
    lum = 0.2126 * base[0] + 0.7152 * base[1] + 0.0722 * base[2]
    if lum >= 0.45:
        hi = tuple(min(1.0, c + (1.0 - c) * 0.55) for c in base)
        lo = tuple(c * 0.86 for c in base)
    else:
        hi = tuple(min(1.0, c * 1.35 + 0.035) for c in base)
        lo = tuple(c * 0.62 for c in base)
    return hi, lo


def _background(view, realistic):
    try:
        viewer = view.getViewer()
        if realistic:
            hi, lo = realistic_background()
            viewer.setGradientBackground("LINEAR")
            viewer.setGradientBackgroundColor(hi, lo)
        else:
            mode, flat, top, bottom, mid = classic_background()
            viewer.setBackgroundColor(*flat)
            if mid is None:
                viewer.setGradientBackgroundColor(top, bottom)
            else:
                viewer.setGradientBackgroundColor(top, bottom, mid)
            viewer.setGradientBackground(mode)
    except Exception as exc:
        App.Console.PrintLog("[HD] realistic display: background not set (%s)\n" % exc)


_redraw_timer = [None]


def _redraw_soon():
    if _redraw_timer[0] is None:
        from PySide import QtCore
        t = QtCore.QTimer()
        t.setSingleShot(True)
        t.timeout.connect(_redraw)
        _redraw_timer[0] = t
    if not _redraw_timer[0].isActive():
        _redraw_timer[0].start(REDRAW_MS)


def _redraw():
    for v in _views():
        try:
            v.graphicsView().viewport().update()
        except Exception:
            pass


def _child_named(group, name):
    try:
        for i in range(group.getNumChildren()):
            child = group.getChild(i)
            if child.getName().getString() == name:
                return i, child
    except Exception:
        pass
    return -1, None


def _child_of_type(group, type_name):
    from pivy import coin
    kind = coin.SoType.fromName(type_name)
    if kind.isBad():
        return -1, None
    for i in range(group.getNumChildren()):
        child = group.getChild(i)
        if child.isOfType(kind):
            return i, child
    return -1, None


def _remove_ours(group):
    removed = 0
    if group is None:
        return 0
    for i in range(group.getNumChildren() - 1, -1, -1):
        if group.getChild(i).getName().getString() in OUR_NAMES:
            group.removeChild(i)
            removed += 1
    return removed


def _alpha_test_node():
    from pivy import coin
    if not hasattr(coin, "SoAlphaTest"):
        return None
    node = coin.SoAlphaTest()
    node.setName(ALPHA_NAME)
    node.function = coin.SoAlphaTest.GREATER
    node.value = 0.01
    return node


def _blend_node():
    from pivy import coin
    node = coin.SoTransparencyType()
    node.setName(BLEND_NAME)
    node.value = coin.SoTransparencyType.BLEND
    return node


def _polyline_count(lineset):
    try:
        values = lineset.coordIndex.getValues(0)
        n = sum(1 for v in values if v < 0)
        if values and values[-1] >= 0:
            n += 1
        return n
    except Exception:
        return -1


class _Decor(object):
    def __init__(self, key, vp):
        self.key = key
        self.vp = vp
        self.flat = self.normal = self.lineset = None
        self.mat = self.style = self.bind = self.emat = self.pmat = None
        self.points = None
        self.classes = None
        self.cls = None
        self.state = None
        self.shape = None
        self.sensor = None
        self.inserted = held_nodes.Inserted()
        self.held = held_nodes.Held()

    def find(self):
        root = self.vp.RootNode
        _i, switch = _child_named(root, "ModeSwitch")
        if switch is None:
            return False
        _i, self.flat = _child_named(switch, "FlatRoot")
        _i, self.normal = _child_named(switch, "NormalRoot")
        if self.flat is None:
            return False
        self.points = None
        if self.normal is not None:
            _i, edge = _child_named(self.normal, "Edge")
            if edge is not None:
                _i, self.lineset = _child_of_type(edge, "SoBrepEdgeSet")
            _i, self.points = _child_named(self.normal, "PointsRoot")
        return True

    def attach(self):
        from pivy import coin
        if not self.find():
            return False
        self.mat = coin.SoMaterial()
        self.mat.setName(MAT_NAME)
        for field in (self.mat.ambientColor, self.mat.diffuseColor, self.mat.emissiveColor, self.mat.shininess,
                      self.mat.transparency):
            field.setIgnored(True)
        self.material()
        index, _faces = _child_of_type(self.flat, "SoBrepFaceSet")
        self.inserted = held_nodes.Inserted()
        if index < 0:
            return False
        self.held.hold(self.flat, self.normal, self.points, self.lineset)

        for k, node in enumerate((self.mat, _callback_node(_bind, BIND_NAME))):
            self.inserted.put(self.flat, node, index + k)
        unbind = _callback_node(_unbind, UNBIND_NAME)
        self.inserted.put(self.flat, unbind, index + 3)
        if self.normal is not None and self.lineset is not None and _has_faces(self.vp) and "noedges" not in _debug:
            index, _edge = _child_named(self.normal, "Edge")
            self.style = coin.SoDrawStyle()
            self.style.setName(EDGE_STYLE_NAME)
            for field in (self.style.style, self.style.pointSize, self.style.linePattern):
                field.setIgnored(True)
            self.style.lineWidth = pbr.EDGE_WIDTH
            self.style.setOverride(True)
            self.bind = coin.SoMaterialBinding()
            self.bind.setName(EDGE_BIND_NAME)
            self.bind.value = coin.SoMaterialBinding.OVERALL
            self.bind.setOverride(True)
            self.emat = coin.SoMaterial()
            self.emat.setName(EDGE_MAT_NAME)
            for field in (self.emat.ambientColor, self.emat.emissiveColor, self.emat.shininess):
                field.setIgnored(True)
            self.emat.specularColor.setValue(coin.SbColor(0.0, 0.0, pbr.LINE_MARK))
            self.emat.setOverride(True)

            nodes = [_blend_node(), _alpha_test_node(), self.style, self.bind, self.emat]
            for k, node in enumerate([n for n in nodes if n is not None]):
                self.inserted.put(self.normal, node, index + k)
            if self.points is not None and "nopoints" not in _debug:
                pindex, _p = _child_of_type(self.points, "SoBrepPointSet")
                pstyle = coin.SoDrawStyle()
                pstyle.setName(POINT_STYLE_NAME)
                for field in (pstyle.style, pstyle.lineWidth, pstyle.linePattern):
                    field.setIgnored(True)
                pstyle.pointSize = pbr.EDGE_WIDTH
                pstyle.setOverride(True)
                self.pmat = coin.SoMaterial()
                self.pmat.setName(POINT_MAT_NAME)
                for field in (self.pmat.ambientColor, self.pmat.emissiveColor, self.pmat.shininess):
                    field.setIgnored(True)
                self.pmat.specularColor.setValue(coin.SbColor(0.0, 0.0, pbr.LINE_MARK))
                self.pmat.setOverride(True)
                if pindex < 0:
                    pindex = self.points.getNumChildren()
                for k, node in enumerate((pstyle, self.pmat)):
                    self.inserted.put(self.points, node, pindex + k)
            self.style_edges()
            self.sensor = coin.SoFieldSensor(self._lines_changed, None)
            self.sensor.setPriority(0)
            self.sensor.attach(self.lineset.coordIndex)
        return True

    def detach(self):
        if self.sensor is not None:
            try:
                self.sensor.detach()
            except Exception:
                pass
            self.sensor = None
        self.inserted.take_out("realistic display: a node")
        self.flat = self.normal = self.points = self.lineset = None
        self.held.release()
        self.mat = self.style = self.bind = self.emat = self.pmat = None

    def material(self):
        cls, metal, rough = classify_view_provider(self.vp)
        self.cls = cls
        if self.mat is not None:
            from pivy import coin
            self.mat.specularColor.setValue(coin.SbColor(*pbr.specular_code(metal, rough)))

    def edge_rgb(self):
        try:
            c = self.vp.LineColor[:3]
            if pbr.luminance(c) > 0.25:
                return tuple(c)
        except Exception:
            pass
        return pbr.EDGE_RGB

    def style_edges(self):
        if self.emat is None:
            return
        from pivy import coin
        rgb = self.edge_rgb()
        if self.pmat is not None:
            self.pmat.diffuseColor.setValue(coin.SbColor(*rgb))
            self.pmat.transparency.setValue(0.0)
        count = _polyline_count(self.lineset)
        if self.classes is not None and count == len(self.classes) and count > 0:
            colours, transparencies = pbr.edge_style(self.classes, tangent_edges(), rgb)
            self.emat.diffuseColor.setValues(0, len(colours), [tuple(c) for c in colours])
            self.emat.diffuseColor.setNum(len(colours))
            self.emat.transparency.setValues(0, len(transparencies), transparencies)
            self.emat.transparency.setNum(len(transparencies))

            self.bind.value = coin.SoMaterialBinding.PER_FACE
        else:
            if self.classes is not None and count != len(self.classes):
                _stats["mismatch"] += 1
                if len(_stats["mismatches"]) < 20:
                    _stats["mismatches"].append((self.key, count, len(self.classes)))
            self.emat.diffuseColor.setValue(coin.SbColor(*rgb))
            self.emat.transparency.setValue(1.0 - pbr.EDGE_ALPHA["sharp"])
            self.bind.value = coin.SoMaterialBinding.OVERALL

    def _lines_changed(self, _data, _sensor):
        try:
            count = _polyline_count(self.lineset)
            if self.classes is None or count != len(self.classes):
                if self.bind is not None:
                    from pivy import coin
                    if self.bind.value.getValue() != coin.SoMaterialBinding.OVERALL:
                        self.classes = None
                        self.style_edges()
                _queue_key(self.key)
        except Exception:
            pass

    def classify_step(self, budget_s):
        obj = self.vp.Object
        shape = obj.Shape
        if shape is None or shape.isNull():
            self.classes = []
            return True
        if self.state is None or self.shape is None or not shape.isPartner(self.shape):
            self.state = None
            self.shape = shape
            known = _class_cache.get(self.key) or _class_cache.get(_original_of(self.key))
            if known is not None and known[0].isPartner(shape):
                self.classes = known[1]
                _class_cache[self.key] = (shape, known[1])
                self.style_edges()
                return True
        t = time.perf_counter()
        classes, self.state = pbr.edge_classes(shape, budget_s=budget_s, state=self.state)
        _stats["classify_s"] += time.perf_counter() - t
        if classes is None:
            return False
        self.classes = classes
        _class_cache[self.key] = (shape, classes)
        _stats["classified"] += 1
        _stats["edges"] += len(classes)
        _stats["smooth"] += sum(1 for c in classes if c == pbr.SMOOTH)
        self.style_edges()
        return True


def _original_of(key):
    try:
        from hybriddesign.gui import view_lod
        manager = view_lod.manager()
        entry = manager.aliases.get(key) if manager is not None else None
        return entry[0] if entry else None
    except Exception:
        return None


def _has_faces(vp):
    try:
        shape = vp.Object.Shape
        return shape is not None and not shape.isNull() and shape.countElement("Face") > 0
    except Exception:
        return False


def classify_view_provider(vp):
    obj = vp.Object
    diffuse, specular, shininess, transparency = (0.8, 0.8, 0.8), None, None, 0.0
    try:
        mats = vp.ShapeAppearance
        if mats:
            m = mats[0]
            diffuse = tuple(m.DiffuseColor[:3])
            specular = tuple(m.SpecularColor[:3])
            shininess = m.Shininess
            transparency = m.Transparency
    except Exception:
        try:
            diffuse = tuple(vp.ShapeColor[:3])
            transparency = vp.Transparency / 100.0
        except Exception:
            pass
    material = ""
    try:
        sm = getattr(obj, "ShapeMaterial", None)
        if sm is not None:
            props = {}
            try:
                ap = sm.AppearanceProperties
                for key in ("Metallic", "Roughness"):
                    if key in ap and str(ap[key]).strip():
                        props[key] = float(str(ap[key]).split()[0])
            except Exception:
                pass
            if "Metallic" in props and "Roughness" in props:
                material = props
            else:
                material = sm.Name or ""
    except Exception:
        pass
    names = [getattr(obj, "Label", ""), getattr(obj, "Name", "")]
    try:
        doc = obj.Document
        names.append(doc.Label)
        names.append(os.path.splitext(os.path.basename(doc.FileName or ""))[0])
        for parent in obj.InList[:3]:
            names.append(parent.Label)
    except Exception:
        pass
    return pbr.classify(diffuse, specular, shininess, transparency, material, names)


def _is_part_view_provider(vp):
    try:
        root = vp.RootNode
    except Exception:
        return False
    _i, switch = _child_named(root, "ModeSwitch")
    if switch is None:
        return False
    _i, flat = _child_named(switch, "FlatRoot")
    return flat is not None


def _is_part_feature(obj):
    try:
        return obj.isDerivedFrom("Part::Feature")
    except Exception:
        return False


def _in_queue(key):
    if len(_queued) != len(_queue):
        _queued.clear()
        _queued.update(_queue)
    return key in _queued


def _enqueue(key):
    if not _in_queue(key):
        _queue.append(key)
        _queued.add(key)


def _queue_key(key):
    if not _covered(key[0]):
        return
    _enqueue(key)
    _arm()


def _queue_all():
    Gui = _gui()
    first, later = [], []
    for name, doc in App.listDocuments().items():
        if getattr(doc, "Temporary", False) or not _covered(name):
            continue
        for obj in doc.Objects:
            key = (name, obj.Name)
            try:
                vp = obj.ViewObject
                (first if vp is not None and vp.isVisible() else later).append(key)
            except Exception:
                later.append(key)
    for key in first + later:
        _enqueue(key)
    _arm()


def _arm():
    if _timer[0] is None:
        from PySide import QtCore
        t = QtCore.QTimer()
        t.setSingleShot(True)
        t.timeout.connect(_turn)
        _timer[0] = t
    if _queue and not _timer[0].isActive():
        _timer[0].start(TICK_MS)


def _turn():
    if not _on:
        _queue[:] = []
        return
    if main_thread.restore_running():
        if _timer[0] is not None:
            _timer[0].start(OPENING_RETRY_MS)
        return
    t_start = time.perf_counter()
    deadline = t_start + SLICE_MS / 1000.0
    changed = False
    key = None
    while _queue and time.perf_counter() < deadline:
        key = _queue[0]
        try:
            done = _work(key, deadline)
        except Exception as exc:
            App.Console.PrintLog("[HD] realistic display: %s.%s skipped (%s)\n" % (key[0], key[1], exc))
            done = True
        changed = True
        if done:
            _queued.discard(_queue.pop(0))
    _stats["turns"] += 1
    took = (time.perf_counter() - t_start) * 1000.0
    if took > _stats["turn_max_ms"]:
        _stats["turn_max_ms"] = took
        _stats["turn_max_key"] = key
    if changed:
        _redraw_soon()
    if _queue:
        _arm()


def _work(key, deadline):
    doc = App.getDocument(key[0]) if key[0] in App.listDocuments() else None
    obj = doc.getObject(key[1]) if doc is not None else None
    vp = getattr(obj, "ViewObject", None) if obj is not None else None
    if vp is None or not _is_part_feature(obj):
        gone = _decor.pop(key, None)
        if gone is not None:
            gone.detach()
        return True
    d = _decor.get(key)
    if d is not None and d.vp is not vp:
        d.detach()
        d = None
    if d is None:
        if not _is_part_view_provider(vp):
            return True
        d = _Decor(key, vp)
        if not d.attach():
            return True
        _decor[key] = d
        App._hd_pbr_dirty = True
        _stats["decorated"] += 1
        if d.lineset is None:
            return True
    if d.lineset is None or d.emat is None:
        return True
    if d.state is None and _polyline_count(d.lineset) < 2:
        return True

    budget = max(0.001, deadline - time.perf_counter())
    return d.classify_step(budget)


def _undecorate_uncovered():
    for key in [k for k in _decor if not _covered(k[0])]:
        _decor.pop(key).detach()
    _queue[:] = [k for k in _queue if _covered(k[0])]


def _undecorate_all():
    known = bool(_decor)
    for d in list(_decor.values()):
        d.detach()
    _decor.clear()
    _queue[:] = []
    if known or not getattr(App, "_hd_pbr_dirty", False):
        App._hd_pbr_dirty = False
        return
    App._hd_pbr_dirty = False

    for name, doc in App.listDocuments().items():
        for obj in doc.Objects:
            vp = getattr(obj, "ViewObject", None)
            try:
                root = vp.RootNode if vp is not None else None
            except Exception:
                root = None
            if root is None:
                continue
            _i, switch = _child_named(root, "ModeSwitch")
            if switch is None:
                continue
            for group_name in ("FlatRoot", "NormalRoot"):
                _i, group = _child_named(switch, group_name)
                _remove_ours(group)
                if group is not None and group_name == "NormalRoot":
                    _i, points = _child_named(group, "PointsRoot")
                    _remove_ours(points)


def apply(on=None):
    global _on
    front = App.ActiveDocument
    if on and front is not None:
        _docs.add(front.Name)
    elif on is False:
        _docs.clear() if front is None else _docs.discard(front.Name)
    if not glsl_available():
        _docs.clear()
    _reach()
    worn = _views(worn=True)
    if (_docs or look() == "Realistic") and glsl_available():
        for v in _views():
            try:
                if v in worn:
                    attach_view(v)
                    _views_seen.add(id(v.graphicsView()))
                elif id(v.graphicsView()) in _views_seen:
                    detach_view(v)
                    _views_seen.discard(id(v.graphicsView()))
            except Exception as exc:
                App.Console.PrintLog("[HD] realistic display: a view kept the classic look (%s)\n" % exc)
        _on = True
        _undecorate_uncovered()
        _queue_all()
    else:
        _on = False
        for v in _views():
            try:
                if id(v.graphicsView()) in _views_seen:
                    detach_view(v)
            except Exception:
                pass
        _views_seen.clear()
        _undecorate_all()
    _redraw()
    return _on


def active(doc=None):
    return bool(_on) and enabled(doc)


def installed():
    return bool(_hooks)


def stats():
    out = dict(_stats)
    out["queue"] = len(_queue)
    out["decor"] = len(_decor)
    out["views"] = len(_views())
    out["programs"] = sum(1 for e in _gl.values() if e[0] is not None)
    out["callbacks"] = _fast["calls"]
    classes = {}
    for d in _decor.values():
        classes[d.cls] = classes.get(d.cls, 0) + 1
    out["classes"] = classes
    return out


def queue_empty():
    return not _queue


def flush(timeout_s=60.0, slice_ms=None):
    global SLICE_MS
    from PySide import QtWidgets
    t0 = time.perf_counter()
    keep = SLICE_MS
    if slice_ms:
        SLICE_MS = float(slice_ms)
    try:
        while _queue and time.perf_counter() - t0 < timeout_s:
            _turn()
            QtWidgets.QApplication.processEvents()
    finally:
        SLICE_MS = keep
    return not _queue


def sync_command():
    try:
        Gui = _gui()
        cmd = Gui.Command.get(COMMAND)
        if cmd is None:
            return
        for action in cmd.getAction():
            if action.isCheckable() and action.isChecked() != active():
                action.blockSignals(True)
                action.setChecked(active())
                action.blockSignals(False)
    except Exception:
        pass


def apply_antialiasing():
    from hybriddesign.gui import viewhook
    Gui = _gui()
    reopened = 0
    try:
        active_doc = Gui.ActiveDocument.Document.Name if Gui.ActiveDocument else None
    except Exception:
        active_doc = None
    for name, gdoc in viewhook.gui_documents():
        try:
            if gdoc.getInEdit() is not None:
                continue
        except Exception:
            pass
        for old in list(gdoc.mdiViewsOfType("Gui::View3DInventor")):
            try:
                camera = old.getCamera()
                new = gdoc.createView("Gui::View3DInventor")
                if new is None:
                    continue
                new.setCamera(camera)
                _close_view(old)
                reopened += 1
            except Exception as exc:
                App.Console.PrintLog("[HD] anti-aliasing: a view of %s was not reopened (%s)\n" % (name, exc))
    try:
        if active_doc:
            Gui.setActiveDocument(active_doc)
    except Exception:
        pass
    if _on:
        for v in _views(worn=True):
            attach_view(v)
    return reopened


def apply_antialiasing_later():
    from PySide import QtCore, QtWidgets

    def attempt():
        if QtWidgets.QApplication.activeModalWidget() is not None:
            QtCore.QTimer.singleShot(300, attempt)
            return
        try:
            n = apply_antialiasing()
            App.Console.PrintLog("[HD] anti-aliasing: %d view(s) reopened with %d samples\n" % (n, antialiasing()))
        except Exception as exc:
            App.Console.PrintLog("[HD] anti-aliasing: views not reopened (%s)\n" % exc)
    QtCore.QTimer.singleShot(0, attempt)


def _close_view(view):
    w = view.graphicsView()
    while w is not None and type(w).__name__ != "QMdiSubWindow":
        w = w.parentWidget()
    if w is not None:
        w.close()


class _AppHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}

    def copy_restored(self, doc):
        if not _on:
            return
        _reach()
        if not _covered(doc.Name):
            return
        for obj in doc.Objects:
            try:
                _enqueue((doc.Name, obj.Name))
            except Exception:
                pass
        _arm()

    def slotChangedObject(self, obj, prop):
        if not _on or prop != "Shape":
            return
        try:
            key = (obj.Document.Name, obj.Name)
        except Exception:
            return
        d = _decor.get(key)
        if d is None:
            _queue_key(key)
            return
        try:
            if d.shape is not None and obj.Shape.isPartner(d.shape):
                return
        except Exception:
            pass
        _queue_key(key)

    def slotCreatedObject(self, obj):
        if _on:
            try:
                _queue_key((obj.Document.Name, obj.Name))
            except Exception:
                pass

    def slotDeletedObject(self, obj):
        try:
            _class_cache.pop((obj.Document.Name, obj.Name), None)
            d = _decor.pop((obj.Document.Name, obj.Name), None)
            if d is not None:
                d.detach()
        except Exception:
            pass

    def slotActivateDocument(self, _doc):
        if _on:
            sync_command()

    def slotDeletedDocument(self, doc):
        _scope.discard(doc.Name)
        if doc.Name in _docs:
            _docs.discard(doc.Name)
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, lambda: (apply(), sync_command()) if _hooks else None)
        for key in [k for k in _class_cache if k[0] == doc.Name]:
            _class_cache.pop(key, None)
        for key in [k for k in _decor if k[0] == doc.Name]:
            _decor.pop(key).detach()
        _queue[:] = [k for k in _queue if k[0] != doc.Name]


class _GuiHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}
    HD_PROPS = {"slotChangedObject": ("ShapeAppearance", "ShapeColor", "Transparency", "DiffuseColor", "LineColor", "Visibility",
                                      "DisplayMode")}

    def slotCreatedObject(self, vp):
        if _on:
            try:
                _queue_key((vp.Object.Document.Name, vp.Object.Name))
            except Exception:
                pass

    def slotChangedObject(self, vp, prop):
        if not _on:
            return
        if prop not in self.HD_PROPS["slotChangedObject"]:
            return
        try:
            key = (vp.Object.Document.Name, vp.Object.Name)
        except Exception:
            return
        d = _decor.get(key)
        if prop in ("ShapeAppearance", "ShapeColor", "Transparency", "DiffuseColor"):
            if d is not None:
                d.material()
        elif prop == "LineColor":
            if d is not None:
                d.style_edges()
        elif prop in ("Visibility", "DisplayMode"):
            if d is None or d.classes is None:
                _queue_key(key)

    def slotCreatedDocument(self, gdoc):
        if _on:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, _attach_new_views)


def _attach_new_views(*_args):
    if not _on:
        return
    for v in _views(worn=True):
        key = id(v.graphicsView())
        if key not in _views_seen:
            _views_seen.add(key)
            try:
                attach_view(v)
            except Exception:
                pass


class _ParamHook(object):
    def onChange(self, grp, name):
        try:
            if name == KEY_TANGENT:
                _restyle_edges()
        except Exception as exc:
            App.Console.PrintLog("[HD] realistic display: preference not applied (%s)\n" % exc)


class _ViewParamHook(object):
    NAMES = ("Gradient", "RadialGradient", "BackgroundColor", "BackgroundColor2", "BackgroundColor3",
             "BackgroundColor4", "UseBackgroundColorMid")

    def onChange(self, grp, name):
        if name in ("HighlightColor", "SelectionColor"):
            _pass[0] = None
            _pass_version[0] += 1
            return
        if _on and name in self.NAMES:
            from PySide import QtCore

            QtCore.QTimer.singleShot(0, lambda: [_background(v, True) for v in _views(worn=True)] if _on else None)


def install():
    if not App.GuiUp:
        return None
    if not _hooks:
        _hooks["app"] = _AppHook()
        main_thread.add_app_observer(_hooks["app"])
        _hooks["gui"] = _GuiHook()
        main_thread.add_gui_observer(_hooks["gui"])
        _hooks["param"] = _ParamHook()
        _hooks["param_group"] = App.ParamGet(PARAM)
        _hooks["param_group"].Attach(_hooks["param"])
        _hooks["view_param"] = _ViewParamHook()
        _hooks["view_group"] = App.ParamGet(VIEW_PARAM)
        _hooks["view_group"].Attach(_hooks["view_param"])
        try:
            Gui = _gui()
            from PySide import QtWidgets
            mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
            if mdi is not None:
                mdi.subWindowActivated.connect(_attach_new_views)
                _hooks["mdi"] = mdi
        except Exception as exc:
            App.Console.PrintLog("[HD] realistic display: no view hook (%s)\n" % exc)
    if enabled():
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, lambda: apply(True) if enabled() and not _on else None)
    return _hooks


def uninstall(restore=True):
    global _on
    if _hooks:
        try:
            main_thread.remove_app_observer(_hooks["app"])
            main_thread.remove_gui_observer(_hooks["gui"])
            _hooks["param_group"].Detach(_hooks["param"])
            _hooks["view_group"].Detach(_hooks["view_param"])
            if "mdi" in _hooks:
                _hooks["mdi"].subWindowActivated.disconnect(_attach_new_views)
        except Exception:
            pass
        _hooks.clear()
    if restore:
        _docs.clear()
        apply()
    _on = None
