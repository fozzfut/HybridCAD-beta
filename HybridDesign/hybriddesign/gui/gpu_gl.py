# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""OpenGL 3.3 from Python inside Coin's render traversal: functions, state save/restore, shaders, textures, buffers."""
import ctypes
import sys

GL_NO_ERROR = 0
GL_DEPTH_BUFFER_BIT = 0x00000100
GL_COLOR_BUFFER_BIT = 0x00004000
GL_TRIANGLES = 0x0004
GL_NEVER, GL_LESS, GL_EQUAL, GL_LEQUAL, GL_GREATER, GL_NOTEQUAL, GL_GEQUAL, GL_ALWAYS = range(0x0200, 0x0208)
GL_ZERO, GL_ONE = 0, 1
GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA = 0x0302, 0x0303
GL_FRONT, GL_BACK, GL_FRONT_AND_BACK = 0x0404, 0x0405, 0x0408
GL_CW, GL_CCW = 0x0900, 0x0901
GL_CULL_FACE = 0x0B44
GL_DEPTH_TEST = 0x0B71
GL_STENCIL_TEST = 0x0B90
GL_BLEND = 0x0BE2
GL_SCISSOR_TEST = 0x0C11
GL_ALPHA_TEST = 0x0BC0
GL_DITHER = 0x0BD0
GL_POLYGON_OFFSET_FILL = 0x8037
GL_POLYGON_OFFSET_FACTOR = 0x8038
GL_POLYGON_OFFSET_UNITS = 0x2A00
GL_SAMPLE_ALPHA_TO_COVERAGE = 0x809E
GL_MULTISAMPLE = 0x809D
GL_CLIP_PLANE0 = 0x3000
GL_FRAMEBUFFER_SRGB = 0x8DB9
GL_COLOR_LOGIC_OP = 0x0BF2
GL_RASTERIZER_DISCARD = 0x8C89
GL_PRIMITIVE_RESTART = 0x8F9D
GL_DEPTH_CLAMP = 0x864F

GL_VIEWPORT = 0x0BA2
GL_SCISSOR_BOX = 0x0C10
GL_DEPTH_FUNC = 0x0B74
GL_DEPTH_WRITEMASK = 0x0B72
GL_COLOR_WRITEMASK = 0x0C23
GL_FRONT_FACE = 0x0B46
GL_CULL_FACE_MODE = 0x0B45
GL_POLYGON_MODE = 0x0B40
GL_BLEND_SRC_RGB, GL_BLEND_DST_RGB = 0x80C9, 0x80C8
GL_BLEND_SRC_ALPHA, GL_BLEND_DST_ALPHA = 0x80CB, 0x80CA
GL_BLEND_EQUATION_RGB, GL_BLEND_EQUATION_ALPHA = 0x8009, 0x883D
GL_FUNC_ADD = 0x8006
GL_CURRENT_PROGRAM = 0x8B8D
GL_ACTIVE_TEXTURE = 0x84E0
GL_TEXTURE0 = 0x84C0
GL_TEXTURE_BINDING_2D = 0x8069
GL_ARRAY_BUFFER_BINDING = 0x8894
GL_VERTEX_ARRAY_BINDING = 0x85B5
GL_DRAW_FRAMEBUFFER_BINDING = 0x8CA6
GL_READ_FRAMEBUFFER_BINDING = 0x8CAA
GL_DRAW_BUFFER = 0x0C01
GL_READ_BUFFER = 0x0C02
GL_FILL, GL_LINE = 0x1B02, 0x1B01
GL_MAX_CLIP_PLANES = 0x0D32
GL_SAMPLER_BINDING = 0x8919

GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER = 0x2801, 0x2800
GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T = 0x2802, 0x2803
GL_NEAREST = 0x2600
GL_CLAMP_TO_EDGE = 0x812F
GL_TEXTURE_COMPARE_MODE = 0x884C
GL_RGBA = 0x1908
GL_RG = 0x8227
GL_RED = 0x1903
GL_DEPTH_COMPONENT = 0x1902
GL_FLOAT = 0x1406
GL_UNSIGNED_BYTE = 0x1401
GL_UNSIGNED_INT = 0x1405
GL_RGBA8 = 0x8058
GL_RGBA16F = 0x881A
GL_RGBA32F = 0x8814
GL_RG16F = 0x822F
GL_R32F = 0x822E
GL_DEPTH_COMPONENT32F = 0x8CAC
GL_DEPTH_COMPONENT24 = 0x81A6

GL_FRAMEBUFFER = 0x8D40
GL_READ_FRAMEBUFFER = 0x8CA8
GL_DRAW_FRAMEBUFFER = 0x8CA9
GL_COLOR_ATTACHMENT0 = 0x8CE0
GL_DEPTH_ATTACHMENT = 0x8D00
GL_FRAMEBUFFER_COMPLETE = 0x8CD5

GL_ARRAY_BUFFER = 0x8892
GL_ELEMENT_ARRAY_BUFFER = 0x8893
GL_STATIC_DRAW = 0x88E4
GL_DYNAMIC_DRAW = 0x88E8

GL_VERTEX_SHADER = 0x8B31
GL_FRAGMENT_SHADER = 0x8B30
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82
GL_INFO_LOG_LENGTH = 0x8B84

GL_SAMPLES_PASSED = 0x8914
GL_ANY_SAMPLES_PASSED = 0x8C2F
GL_QUERY_RESULT = 0x8866

GL_VERSION = 0x1F02
GL_RENDERER = 0x1F01
GL_VENDOR = 0x1F00
GL_SHADING_LANGUAGE_VERSION = 0x8B8C
GL_MAJOR_VERSION = 0x821B
GL_MINOR_VERSION = 0x821C

_I, _U, _F, _D, _P, _B = ctypes.c_int, ctypes.c_uint, ctypes.c_float, ctypes.c_double, ctypes.c_void_p, ctypes.c_ubyte
_IP, _UP, _FP, _BP = ctypes.POINTER(_I), ctypes.POINTER(_U), ctypes.POINTER(_F), ctypes.POINTER(_B)
_SIZEIPTR = ctypes.c_ssize_t
_CP = ctypes.c_char_p


PROTOTYPES = {
    "glGetError": (_U, ()),
    "glGetString": (ctypes.c_char_p, (_U,)),
    "glGetIntegerv": (None, (_U, _IP)),
    "glGetFloatv": (None, (_U, _FP)),
    "glGetBooleanv": (None, (_U, _BP)),
    "glIsEnabled": (_B, (_U,)),
    "glEnable": (None, (_U,)),
    "glDisable": (None, (_U,)),
    "glViewport": (None, (_I, _I, _I, _I)),
    "glScissor": (None, (_I, _I, _I, _I)),
    "glDepthFunc": (None, (_U,)),
    "glDepthMask": (None, (_B,)),
    "glColorMask": (None, (_B, _B, _B, _B)),
    "glBlendFuncSeparate": (None, (_U, _U, _U, _U)),
    "glBlendFunc": (None, (_U, _U)),
    "glBlendEquationSeparate": (None, (_U, _U)),
    "glFrontFace": (None, (_U,)),
    "glCullFace": (None, (_U,)),
    "glPolygonMode": (None, (_U, _U)),
    "glPolygonOffset": (None, (_F, _F)),
    "glClearBufferfv": (None, (_U, _I, _FP)),
    "glFlush": (None, ()),
    "glFinish": (None, ()),
    "glReadPixels": (None, (_I, _I, _I, _I, _U, _U, _P)),
    "glPixelStorei": (None, (_U, _I)),
    "glDrawArrays": (None, (_U, _I, _I)),
    "glDrawElements": (None, (_U, _I, _U, _P)),

    "glGenTextures": (None, (_I, _UP)),
    "glDeleteTextures": (None, (_I, _UP)),
    "glBindTexture": (None, (_U, _U)),
    "glActiveTexture": (None, (_U,)),
    "glTexImage2D": (None, (_U, _I, _I, _I, _I, _I, _U, _U, _P)),
    "glTexParameteri": (None, (_U, _U, _I)),
    "glBindSampler": (None, (_U, _U)),

    "glGenFramebuffers": (None, (_I, _UP)),
    "glDeleteFramebuffers": (None, (_I, _UP)),
    "glBindFramebuffer": (None, (_U, _U)),
    "glFramebufferTexture2D": (None, (_U, _U, _U, _U, _I)),
    "glCheckFramebufferStatus": (_U, (_U,)),
    "glDrawBuffers": (None, (_I, _UP)),
    "glDrawBuffer": (None, (_U,)),
    "glReadBuffer": (None, (_U,)),

    "glGenBuffers": (None, (_I, _UP)),
    "glDeleteBuffers": (None, (_I, _UP)),
    "glBindBuffer": (None, (_U, _U)),
    "glBufferData": (None, (_U, _SIZEIPTR, _P, _U)),
    "glGenVertexArrays": (None, (_I, _UP)),
    "glDeleteVertexArrays": (None, (_I, _UP)),
    "glBindVertexArray": (None, (_U,)),
    "glVertexAttribPointer": (None, (_U, _I, _U, _B, _I, _P)),
    "glEnableVertexAttribArray": (None, (_U,)),

    "glCreateShader": (_U, (_U,)),
    "glShaderSource": (None, (_U, _I, ctypes.POINTER(_CP), _IP)),
    "glCompileShader": (None, (_U,)),
    "glGetShaderiv": (None, (_U, _U, _IP)),
    "glGetShaderInfoLog": (None, (_U, _I, _IP, ctypes.c_char_p)),
    "glDeleteShader": (None, (_U,)),
    "glCreateProgram": (_U, ()),
    "glAttachShader": (None, (_U, _U)),
    "glBindAttribLocation": (None, (_U, _U, _CP)),
    "glBindFragDataLocation": (None, (_U, _U, _CP)),
    "glLinkProgram": (None, (_U,)),
    "glGetProgramiv": (None, (_U, _U, _IP)),
    "glGetProgramInfoLog": (None, (_U, _I, _IP, ctypes.c_char_p)),
    "glDeleteProgram": (None, (_U,)),
    "glUseProgram": (None, (_U,)),
    "glGetUniformLocation": (_I, (_U, _CP)),
    "glUniform1i": (None, (_I, _I)),
    "glUniform1f": (None, (_I, _F)),
    "glUniform2f": (None, (_I, _F, _F)),
    "glUniform2i": (None, (_I, _I, _I)),
    "glUniform3f": (None, (_I, _F, _F, _F)),
    "glUniform4f": (None, (_I, _F, _F, _F, _F)),
    "glUniformMatrix4fv": (None, (_I, _I, _B, _FP)),
    "glUniform4fv": (None, (_I, _I, _FP)),
    "glUniform3fv": (None, (_I, _I, _FP)),
    "glUniform3iv": (None, (_I, _I, _IP)),
    "glGetClipPlane": (None, (_U, ctypes.POINTER(_D))),
    "glGetLightfv": (None, (_U, _U, _FP)),
    "glUniformMatrix3fv": (None, (_I, _I, _B, _FP)),

    "glGenQueries": (None, (_I, _UP)),
    "glDeleteQueries": (None, (_I, _UP)),
    "glBeginQuery": (None, (_U, _U)),
    "glEndQuery": (None, (_U,)),
    "glGetQueryObjectuiv": (None, (_U, _U, _UP)),
    "glQueryCounter": (None, (_U, _U)),
    "glBeginConditionalRender": (None, (_U, _U)),
    "glEndConditionalRender": (None, ()),
    "glGetQueryObjectui64v": (None, (_U, _U, ctypes.POINTER(ctypes.c_uint64))),
}

_FUNCTYPE = ctypes.WINFUNCTYPE if sys.platform == "win32" else ctypes.CFUNCTYPE


class Unavailable(RuntimeError):
    pass


class GL(object):
    def __init__(self, ctx):
        self.missing = []
        for name, (restype, argtypes) in PROTOTYPES.items():
            address = 0
            try:
                address = ctx.getProcAddress(name.encode("ascii"))
            except Exception:
                address = 0
            if isinstance(address, int) and address:
                setattr(self, name, _FUNCTYPE(restype, *argtypes)(address))
            else:
                self.missing.append(name)

        optional = {"glBindSampler", "glBindFragDataLocation", "glDrawBuffer", "glReadBuffer", "glGetClipPlane",
                    "glGetLightfv", "glQueryCounter", "glGetQueryObjectui64v", "glBeginConditionalRender",
                    "glEndConditionalRender"}
        if [n for n in self.missing if n not in optional]:
            raise Unavailable("OpenGL entry points missing: %s" % ", ".join(self.missing[:8]))
        self._iv = (_I * 4)()
        self._bv = (_B * 4)()

    def integer(self, pname):
        self._iv[0] = 0
        self.glGetIntegerv(pname, self._iv)
        return int(self._iv[0])

    def integers(self, pname, n):
        out = (_I * max(n, 4))()
        self.glGetIntegerv(pname, out)
        return [int(out[i]) for i in range(n)]

    def booleans(self, pname, n):
        out = (_B * max(n, 4))()
        self.glGetBooleanv(pname, out)
        return [int(out[i]) for i in range(n)]

    def enabled(self, cap):
        return bool(self.glIsEnabled(cap))

    def string(self, pname):
        try:
            value = self.glGetString(pname)
            return value.decode("latin-1", "replace") if value else ""
        except Exception:
            return ""

    def errors(self, limit=16):
        out = []
        for _ in range(limit):
            code = int(self.glGetError())
            if code == GL_NO_ERROR:
                break
            out.append(code)
        return out

    def version(self):
        major = self.integer(GL_MAJOR_VERSION)
        minor = self.integer(GL_MINOR_VERSION)
        if major <= 0:
            self.errors()
            text = self.string(GL_VERSION).split(" ")[0]
            try:
                major, minor = (int(x) for x in text.split(".")[:2])
            except Exception:
                major, minor = 0, 0
        return major, minor

    def _gen(self, fn):
        out = (_U * 1)()
        fn(1, out)
        return int(out[0])

    def _delete(self, fn, name):
        if name:
            out = (_U * 1)(name)
            fn(1, out)

    def gen_texture(self):
        return self._gen(self.glGenTextures)

    def delete_texture(self, name):
        self._delete(self.glDeleteTextures, name)

    def gen_framebuffer(self):
        return self._gen(self.glGenFramebuffers)

    def delete_framebuffer(self, name):
        self._delete(self.glDeleteFramebuffers, name)

    def gen_buffer(self):
        return self._gen(self.glGenBuffers)

    def delete_buffer(self, name):
        self._delete(self.glDeleteBuffers, name)

    def gen_vertex_array(self):
        return self._gen(self.glGenVertexArrays)

    def delete_vertex_array(self, name):
        self._delete(self.glDeleteVertexArrays, name)

    def gen_query(self):
        return self._gen(self.glGenQueries)

    def delete_query(self, name):
        self._delete(self.glDeleteQueries, name)

    def query_result(self, name):
        out = (_U * 1)()
        self.glGetQueryObjectuiv(name, GL_QUERY_RESULT, out)
        return int(out[0])

    def texture_2d(self, width, height, internal, fmt, kind):
        name = self.gen_texture()
        self.glBindTexture(GL_TEXTURE_2D, name)
        self.glTexImage2D(GL_TEXTURE_2D, 0, internal, int(width), int(height), 0, fmt, kind, None)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        if fmt == GL_DEPTH_COMPONENT:
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_COMPARE_MODE, 0)
        return name

    def upload_texture(self, name, width, height, internal, fmt, kind, data):
        self.glBindTexture(GL_TEXTURE_2D, name)
        self.glTexImage2D(GL_TEXTURE_2D, 0, internal, int(width), int(height), 0, fmt, kind, data)

    def framebuffer(self, colours, depth):
        name = self.gen_framebuffer()
        self.glBindFramebuffer(GL_FRAMEBUFFER, name)
        for i, tex in enumerate(colours):
            self.glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0 + i, GL_TEXTURE_2D, tex, 0)
        if depth:
            self.glFramebufferTexture2D(GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_TEXTURE_2D, depth, 0)
        buffers = (_U * max(len(colours), 1))(*[GL_COLOR_ATTACHMENT0 + i for i in range(len(colours))])
        if colours:
            self.glDrawBuffers(len(colours), buffers)
        status = int(self.glCheckFramebufferStatus(GL_FRAMEBUFFER))
        if status != GL_FRAMEBUFFER_COMPLETE:
            self.delete_framebuffer(name)
            raise Unavailable("framebuffer incomplete (0x%04X)" % status)
        return name

    def buffer(self, target, data_bytes, usage=GL_STATIC_DRAW):
        name = self.gen_buffer()
        self.glBindBuffer(target, name)
        self.glBufferData(target, len(data_bytes), data_bytes, usage)
        return name

    def program(self, vertex, fragment, attributes=(), outputs=()):
        shaders = []
        try:
            for kind, src in ((GL_VERTEX_SHADER, vertex), (GL_FRAGMENT_SHADER, fragment)):
                sh = int(self.glCreateShader(kind))
                text = ctypes.c_char_p(src.encode("ascii"))
                self.glShaderSource(sh, 1, ctypes.byref(text), None)
                self.glCompileShader(sh)
                ok = (_I * 1)()
                self.glGetShaderiv(sh, GL_COMPILE_STATUS, ok)
                shaders.append(sh)
                if not ok[0]:
                    raise Unavailable("shader: %s" % self._log(self.glGetShaderiv, self.glGetShaderInfoLog, sh))
            prog = int(self.glCreateProgram())
            for sh in shaders:
                self.glAttachShader(prog, sh)
            for i, name in enumerate(attributes):
                self.glBindAttribLocation(prog, i, name.encode("ascii"))
            if hasattr(self, "glBindFragDataLocation"):
                for i, name in enumerate(outputs):
                    self.glBindFragDataLocation(prog, i, name.encode("ascii"))
            self.glLinkProgram(prog)
            ok = (_I * 1)()
            self.glGetProgramiv(prog, GL_LINK_STATUS, ok)
            if not ok[0]:
                log = self._log(self.glGetProgramiv, self.glGetProgramInfoLog, prog)
                self.glDeleteProgram(prog)
                raise Unavailable("program: %s" % log)
            return prog
        finally:
            for sh in shaders:
                self.glDeleteShader(sh)

    def _log(self, getiv, getlog, name):
        n = (_I * 1)()
        getiv(name, GL_INFO_LOG_LENGTH, n)
        size = max(int(n[0]), 1)
        buf = ctypes.create_string_buffer(size)
        getlog(name, size, None, buf)
        return buf.value.decode("latin-1", "replace").strip()[:600]

    def uniforms(self, prog, names):
        return dict((n, int(self.glGetUniformLocation(prog, n.encode("ascii")))) for n in names)


ENABLES = (GL_DEPTH_TEST, GL_BLEND, GL_SCISSOR_TEST, GL_CULL_FACE, GL_STENCIL_TEST, GL_POLYGON_OFFSET_FILL,
           GL_SAMPLE_ALPHA_TO_COVERAGE, GL_FRAMEBUFFER_SRGB, GL_COLOR_LOGIC_OP, GL_RASTERIZER_DISCARD,
           GL_PRIMITIVE_RESTART, GL_DEPTH_CLAMP, GL_DITHER)

COMPAT_ENABLES = (GL_ALPHA_TEST,)
UNITS = 4


class State(object):
    __slots__ = ("values", "clip_planes", "compat")

    def __init__(self):
        self.values = None
        self.clip_planes = 0
        self.compat = True

    def save(self, gl):
        v = {}
        v["draw_fb"] = gl.integer(GL_DRAW_FRAMEBUFFER_BINDING)
        v["read_fb"] = gl.integer(GL_READ_FRAMEBUFFER_BINDING)
        v["viewport"] = gl.integers(GL_VIEWPORT, 4)
        v["scissor"] = gl.integers(GL_SCISSOR_BOX, 4)
        v["program"] = gl.integer(GL_CURRENT_PROGRAM)
        v["vao"] = gl.integer(GL_VERTEX_ARRAY_BINDING)
        v["array_buffer"] = gl.integer(GL_ARRAY_BUFFER_BINDING)
        v["active_texture"] = gl.integer(GL_ACTIVE_TEXTURE)
        units = []
        for i in range(UNITS):
            gl.glActiveTexture(GL_TEXTURE0 + i)
            units.append((gl.integer(GL_TEXTURE_BINDING_2D), gl.integer(GL_SAMPLER_BINDING)))
        gl.glActiveTexture(v["active_texture"])
        v["units"] = units
        v["enables"] = [(cap, gl.enabled(cap)) for cap in ENABLES]
        if self.compat:
            compat = [(cap, gl.enabled(cap)) for cap in COMPAT_ENABLES]
            if gl.errors():
                self.compat = False
                compat = []
            v["compat_enables"] = compat
        else:
            v["compat_enables"] = []
        if not self.clip_planes:
            self.clip_planes = max(0, min(gl.integer(GL_MAX_CLIP_PLANES), 8))
        v["clip"] = [(GL_CLIP_PLANE0 + i, gl.enabled(GL_CLIP_PLANE0 + i)) for i in range(self.clip_planes)]
        v["depth_func"] = gl.integer(GL_DEPTH_FUNC)
        v["depth_mask"] = gl.booleans(GL_DEPTH_WRITEMASK, 1)[0]
        v["color_mask"] = gl.booleans(GL_COLOR_WRITEMASK, 4)
        v["blend"] = [gl.integer(p) for p in (GL_BLEND_SRC_RGB, GL_BLEND_DST_RGB, GL_BLEND_SRC_ALPHA,
                                              GL_BLEND_DST_ALPHA, GL_BLEND_EQUATION_RGB, GL_BLEND_EQUATION_ALPHA)]
        v["front_face"] = gl.integer(GL_FRONT_FACE)
        f = (_F * 2)()
        gl.glGetFloatv(GL_POLYGON_OFFSET_FACTOR, f)
        u = (_F * 2)()
        gl.glGetFloatv(GL_POLYGON_OFFSET_UNITS, u)
        v["polygon_offset"] = (float(f[0]), float(u[0]))
        v["cull_mode"] = gl.integer(GL_CULL_FACE_MODE)
        v["polygon_mode"] = gl.integers(GL_POLYGON_MODE, 2)
        v["draw_buffer"] = gl.integer(GL_DRAW_BUFFER)
        v["read_buffer"] = gl.integer(GL_READ_BUFFER)
        self.values = v
        return v

    def restore(self, gl):
        v = self.values
        if v is None:
            return
        gl.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, v["draw_fb"])
        gl.glBindFramebuffer(GL_READ_FRAMEBUFFER, v["read_fb"])
        if hasattr(gl, "glDrawBuffer") and v["draw_buffer"]:
            gl.glDrawBuffer(v["draw_buffer"])
        if hasattr(gl, "glReadBuffer") and v["read_buffer"]:
            gl.glReadBuffer(v["read_buffer"])
        gl.glViewport(*v["viewport"])
        gl.glScissor(*v["scissor"])
        gl.glUseProgram(v["program"])
        gl.glBindVertexArray(v["vao"])
        gl.glBindBuffer(GL_ARRAY_BUFFER, v["array_buffer"])
        for i, (tex, sampler) in enumerate(v["units"]):
            gl.glActiveTexture(GL_TEXTURE0 + i)
            gl.glBindTexture(GL_TEXTURE_2D, tex)
            if hasattr(gl, "glBindSampler"):
                gl.glBindSampler(i, sampler)
        gl.glActiveTexture(v["active_texture"])
        for cap, on in v["enables"] + v["compat_enables"] + v["clip"]:
            (gl.glEnable if on else gl.glDisable)(cap)
        gl.glDepthFunc(v["depth_func"])
        gl.glDepthMask(v["depth_mask"])
        gl.glColorMask(*v["color_mask"])
        b = v["blend"]
        gl.glBlendFuncSeparate(b[0], b[1], b[2], b[3])
        gl.glBlendEquationSeparate(b[4], b[5])
        gl.glFrontFace(v["front_face"])
        gl.glPolygonOffset(*v["polygon_offset"])
        gl.glCullFace(v["cull_mode"])

        front, back = v["polygon_mode"][0] or GL_FILL, v["polygon_mode"][1] or GL_FILL
        if front == back or not self.compat:
            gl.glPolygonMode(GL_FRONT_AND_BACK, front)
        else:
            gl.glPolygonMode(GL_FRONT, front)
            gl.glPolygonMode(GL_BACK, back)

    def snapshot(self, gl):
        keep = self.values
        try:
            return dict(self.save(gl))
        finally:
            self.values = keep
