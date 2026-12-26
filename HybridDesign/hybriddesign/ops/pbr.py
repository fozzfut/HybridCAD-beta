# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Realistic display: the materials, the light and the GLSL program - pure logic, no Coin, no Qt."""
import math

MARK = 0.3125
LINE_MARK = 0.6875
MARK_TOLERANCE = 0.002


CLASSES = {
    "steel": (0.82, 0.30),
    "black_anodized": (0.25, 0.55),
    "black_oxide": (0.55, 0.42),
    "metal_tinted": (0.82, 0.30),
    "plastic": (0.0, 0.62),
    "aluminium_milled": (0.35, 0.55),
    "anodized_colour": (0.30, 0.48),
    "satin_metal": (0.55, 0.45),
    "stainless": (0.85, 0.25),
    "rubber": (0.0, 0.85),
    "clear": (0.0, 0.08),
    "painted": (0.0, 0.42),
    "default": (0.0, 0.50),
}
DEFAULT_CLASS = "default"


MATERIAL_WORDS = (
    (("stainless", "inox", "1.4301", "1.4305", "1.4404", "aisi 304", "aisi 316", "a2-", "a4-"), "stainless"),
    (("steel", "stahl", "st37", "s235", "s355", "c45", "42crmo", "iron", "cast", "gcr15", "100cr6"), "steel"),
    (("alumin", "6061", "6082", "7075", "2024", "almg", "alsi", "d16", "amg"), "aluminium_milled"),
    (("brass", "bronze", "copper", "messing", "cuzn", "cusn"), "metal_tinted"),
    (("rubber", "nbr", "epdm", "fkm", "viton", "silicone", "neoprene", "polyurethane", "pu "), "rubber"),
    (("glass", "pmma", "acrylic", "plexi", "polycarbonate", "quartz", "sapphire"), "clear"),
    (("pla", "abs", "petg", "pet", "nylon", "pa6", "pa12", "pom", "delrin", "acetal", "peek", "ptfe", "hdpe",
      "plastic", "polyamide", "polypropylene", "polyethylene", "resin"), "plastic"),
)

STEEL_PART_WORDS = ("screw", "bolt", "nut", "washer", "pin", "dowel", "rail", "carriage", "bearing", "shaft",
                    "ballscrew", "ball screw", "spring", "iso4762", "iso4017", "iso4014", "iso4032", "iso7089",
                    "iso7380", "iso10642", "iso1207", "iso1580", "iso8734", "iso8735", "iso2338", "din912",
                    "din933", "din934", "din125", "din7984", "din7991", "din6325", "hgr", "hgh", "mgn", "sfu",
                    "sfnu", "screw shank", "shank", "socket", "coupling", "bk12", "bf12", "fk12", "ff12")
PLASTIC_PART_WORDS = ("cable", "chain", "drag", "connector", "plug", "grommet", "clip", "clamp", "tie", "sleeve",
                      "insulat", "housing cap", "cover cap", "led", "lens", "knob", "button")


def srgb_to_linear(c):
    c = max(0.0, min(1.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    r, g, b = (srgb_to_linear(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def saturation(rgb):
    hi, lo = max(rgb[:3]), min(rgb[:3])
    return 0.0 if hi <= 1e-6 else (hi - lo) / hi


def _has(text, words):
    t = " " + (text or "").lower().replace("_", " ").replace("-", " ") + " "
    compact = t.replace(" ", "")
    for w in words:
        w2 = w.lower().replace("_", " ").replace("-", " ")
        if w2.strip() and (w2 in t or w2.replace(" ", "") in compact):
            return True
    return False


def classify(diffuse, specular=None, shininess=None, transparency=0.0, material="", names=()):
    if isinstance(material, dict):
        metal = material.get("Metallic")
        rough = material.get("Roughness")
        if metal is not None and rough is not None:
            return "material", _clamp(metal), _clamp(rough, 0.04)
        material = material.get("Name", "")
    name = (material or "").strip()
    if name and name.lower() not in ("default", "none"):
        for words, cls in MATERIAL_WORDS:
            if _has(name, words):
                return _out(cls)
    if transparency is not None and float(transparency) >= 0.3:
        return _out("clear")
    text = " ".join(n for n in names if n)
    lum = luminance(diffuse)
    sat = saturation(diffuse)
    if _has(text, ("brass", "bronze", "copper", "messing")):
        return _out("metal_tinted")
    if _has(text, ("stainless", "inox")):
        return _out("stainless")
    if _has(text, STEEL_PART_WORDS):
        if lum < 0.03:
            return _out("black_oxide")
        if sat > 0.35:
            return _out("metal_tinted") if lum > 0.08 else _out("black_oxide")
        return _out("steel")
    if _has(text, PLASTIC_PART_WORDS) and sat > 0.25:
        return _out("plastic")

    if specular is not None and shininess is not None:
        spec_lum = luminance(specular)
        if spec_lum > 0.5 and float(shininess) > 0.45 and sat > 0.3:
            return _out("metal_tinted")
    if sat > 0.35:
        if lum > 0.18 and _warm(diffuse):
            return _out("plastic")
        return _out("anodized_colour")
    if lum < 0.035:
        return _out("black_anodized")
    if lum < 0.25:
        return _out("satin_metal")
    if lum < 0.62:
        return _out("steel")
    return _out("aluminium_milled")


def _warm(rgb):
    r, g, b = rgb[:3]
    return r >= g and r > b * 1.4


def _clamp(v, lo=0.0, hi=1.0):
    return max(lo, min(hi, float(v)))


def _out(cls):
    metal, rough = CLASSES[cls]
    return cls, metal, rough


def specular_code(metal, rough):
    return (_clamp(metal), _clamp(rough, 0.04), MARK)


EXPOSURE = 0.92
KEY = ((-0.42, 0.62, 0.66), 1.5)
FILL = ((0.78, -0.18, 0.60), 0.35)
ENV_INTENSITY = 0.55


GROUND = (1.60, 1.55, 1.50)
HORIZON = (2.30, 2.30, 2.30)
SKY = (2.50, 2.50, 2.55)

SOFTBOXES = (
    ((0.0, 1.0, 0.35), 9.0, (7.2, 7.2, 7.2)),
    ((-0.80, 0.45, 0.60), 14.0, (6.0, 5.96, 5.9)),
    ((0.85, 0.05, 0.50), 11.0, (3.0, 3.04, 3.1)),
    ((0.20, 0.60, -0.75), 20.0, (4.4, 4.4, 4.5)),
    ((0.0, -0.25, 1.0), 3.0, (1.5, 1.5, 1.5)),
)


def _norm(v):
    n = math.sqrt(sum(c * c for c in v)) or 1.0
    return tuple(c / n for c in v)


def _smoothstep(e0, e1, x):
    import numpy as np
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def gradient(d, width=0.12):
    import numpy as np
    z = d[:, 1:2]
    up = _smoothstep(-width, width, z)
    top = _smoothstep(0.0, 0.6 + width, z)
    ground, horizon, sky = (np.array(c)[None, :] for c in (GROUND, HORIZON, SKY))
    c = ground + (horizon - ground) * up
    return c + (sky - c) * (top * up)


def radiance(d):
    import numpy as np
    out = gradient(d)
    for direction, lam, colour in SOFTBOXES:
        mu = np.array(_norm(direction))
        out = out + np.array(colour)[None, :] * np.exp(lam * (d @ mu - 1.0))[:, None]
    return out


SH_C = (0.429043, 0.511664, 0.743125, 0.886227, 0.247708)


def sh9(n_theta=96, n_phi=192):
    import numpy as np
    theta = (np.arange(n_theta) + 0.5) * math.pi / n_theta
    phi = (np.arange(n_phi) + 0.5) * 2.0 * math.pi / n_phi
    t, p = np.meshgrid(theta, phi, indexing="ij")
    st = np.sin(t)
    d = np.stack([st * np.cos(p), st * np.sin(p), np.cos(t)], axis=-1).reshape(-1, 3)
    w = (st * (math.pi / n_theta) * (2.0 * math.pi / n_phi)).reshape(-1, 1)
    L = radiance(d)
    x, y, z = d[:, 0:1], d[:, 1:2], d[:, 2:3]
    basis = [0.282095 * np.ones_like(x), 0.488603 * y, 0.488603 * z, 0.488603 * x, 1.092548 * x * y,
             1.092548 * y * z, 0.315392 * (3.0 * z * z - 1.0), 1.092548 * x * z, 0.546274 * (x * x - y * y)]
    return [tuple(float(v) for v in (L * b * w).sum(axis=0)) for b in basis]


def irradiance_from_sh(coeffs, n):
    L00, L1m1, L10, L11, L2m2, L2m1, L20, L21, L22 = coeffs
    x, y, z = n
    c1, c2, c3, c4, c5 = SH_C
    out = []
    for k in range(3):
        out.append(c1 * L22[k] * (x * x - y * y) + c3 * L20[k] * z * z + c4 * L00[k] - c5 * L20[k]
                   + 2.0 * c1 * (L2m2[k] * x * y + L21[k] * x * z + L2m1[k] * y * z)
                   + 2.0 * c2 * (L11[k] * x + L1m1[k] * y + L10[k] * z))
    return tuple(out)


VERTEX = """#version 120
// HybridDesign realistic display (hybriddesign/ops/pbr.py): positions, normals and colours in eye space.
varying vec3 hdN;
varying vec3 hdP;
varying vec4 hdC;
void main() {
    vec4 pe = gl_ModelViewMatrix * gl_Vertex;
    gl_ClipVertex = pe;                       // FreeCAD's clipping planes (Section) keep working
    hdP = pe.xyz;
    hdN = gl_NormalMatrix * gl_Normal;
    hdC = gl_Color;                           // Coin sends the diffuse colour (and alpha) as the vertex colour
    gl_TexCoord[0] = gl_TextureMatrix[0] * gl_MultiTexCoord0;
    gl_Position = gl_ProjectionMatrix * pe;
}
"""

FRAGMENT = """#version 120
varying vec4 hdC;
void main() {
    if (hdC.a < 0.004) discard;               // a hidden edge (tangent edges "Hidden"): no colour, no depth
    gl_FragColor = hdC;
}
"""

FRAGMENT = """#version 120
// HybridDesign realistic display (hybriddesign/ops/pbr.py). Bound by HybridDesign around the FACES of a part only
// (its lines and vertices are drawn by Coin as before): metal/rough PBR with image-based light and tone mapping.
varying vec3 hdN;
varying vec3 hdP;
varying vec4 hdC;
uniform vec3 hdPassA;                         // FreeCAD's preselection colour: a highlight keeps its own colour
uniform vec3 hdPassB;                         // FreeCAD's selection colour
const float PI = 3.14159265;
const float MARK = %(MARK)s;
const float LINE_MARK = %(LINE_MARK)s;
const vec3 KEY_DIR = vec3(%(KEY_DIR)s);
const vec3 FILL_DIR = vec3(%(FILL_DIR)s);
const float KEY_E = %(KEY_E)s;
const float FILL_E = %(FILL_E)s;
const float ENV_I = %(ENV_I)s;
const float EXPOSURE = %(EXPOSURE)s;
const vec3 GROUND = vec3(%(GROUND)s);
const vec3 HORIZON = vec3(%(HORIZON)s);
const vec3 SKY = vec3(%(SKY)s);
%(SH_CONST)s
%(SG_CONST)s
const vec2 DEFAULT_MR = vec2(%(DEFAULT_MR)s);

vec3 toLinear(vec3 c) {
    c = clamp(c, 0.0, 1.0);
    return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}
vec3 toSrgb(vec3 c) {
    c = clamp(c, 0.0, 1.0);
    return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c));
}
// Khronos PBR Neutral tone mapping (2024), as three.js NeutralToneMapping
vec3 neutral(vec3 color) {
    const float startCompression = 0.8 - 0.04;
    const float desaturation = 0.15;
    float x = min(color.r, min(color.g, color.b));
    float offset = x < 0.08 ? x - 6.25 * x * x : 0.04;
    color -= offset;
    float peak = max(color.r, max(color.g, color.b));
    if (peak < startCompression) return color;
    const float d = 1.0 - startCompression;
    float newPeak = 1.0 - d * d / (peak + d - startCompression);
    color *= newPeak / peak;
    float g = 1.0 - 1.0 / (desaturation * (peak - newPeak) + 1.0);
    return mix(color, vec3(newPeak), g);
}
vec3 irradiance(vec3 n) {                      // Ramamoorthi & Hanrahan 2001, eq. 13
    return SH_A * (n.x * n.x - n.y * n.y) + SH_B * n.z * n.z + SH_C0
         + SH_D * (n.x * n.y) + SH_E * (n.x * n.z) + SH_F * (n.y * n.z)
         + SH_G * n.x + SH_H * n.y + SH_I * n.z;
}
vec3 gradient(vec3 d, float w) {
    float up = smoothstep(-w, w, d.y);
    float top = smoothstep(0.0, 0.6 + w, d.y);
    vec3 c = mix(GROUND, HORIZON, up);
    return mix(c, SKY, top * up);
}
float sg(vec3 mu, float lam, float lamR, vec3 r) {   // a soft box convolved with the GGX lobe (both SGs)
    float lp = lam * lamR / (lam + lamR);
    return (lamR / (lam + lamR)) * exp(lp * (dot(mu, r) - 1.0));
}
vec3 envSpecular(vec3 r, float a, float NoV) {
    float lamR = 2.0 / max(a * a, 1e-4) / (4.0 * max(NoV, 0.1));   // Wang et al. 2009, spherical warp
    vec3 c = gradient(r, 0.12 + 0.9 * a);
%(SG_SUM)s
    return c;
}
vec2 envBRDF(float rough, float NoV) {                // Karis 2014, the analytic split-sum fit
    const vec4 c0 = vec4(-1.0, -0.0275, -0.572, 0.022);
    const vec4 c1 = vec4(1.0, 0.0425, 1.04, -0.04);
    vec4 r = rough * c0 + c1;
    float a004 = min(r.x * r.x, exp2(-9.28 * NoV)) * r.x + r.y;
    return vec2(-1.04, 1.04) * a004 + r.zw;
}
vec3 directLight(vec3 N, vec3 V, vec3 L, float E, vec3 diff, vec3 F0, float a, float rough, float NoV) {
    float NoL = dot(N, L);
    if (NoL <= 0.0) return vec3(0.0);
    vec3 H = normalize(L + V);
    float NoH = max(dot(N, H), 0.0);
    float VoH = max(dot(V, H), 0.0);
    float a2 = a * a;
    float dd = NoH * NoH * (a2 - 1.0) + 1.0;
    float D = a2 / (PI * dd * dd);
    float k = (rough + 1.0) * (rough + 1.0) / 8.0;
    float G = (NoL / (NoL * (1.0 - k) + k)) * (NoV / (NoV * (1.0 - k) + k));
    vec3 F = F0 + (1.0 - F0) * pow(1.0 - VoH, 5.0);
    vec3 spec = D * G * F / (4.0 * NoL * NoV + 1e-4);
    return (diff / PI + spec) * E * NoL;
}
void main() {
    vec4 col = hdC;
    vec4 sp = gl_FrontMaterial.specular;
    // FreeCAD draws a preselected or selected face again in the highlight colour (SoBrepFaceSet, BASE_COLOR):
    // it keeps that colour exactly, as in the classic picture; so does anything carrying the line mark
    if (all(lessThan(abs(col.rgb - hdPassA), vec3(0.006))) || all(lessThan(abs(col.rgb - hdPassB), vec3(0.006)))
            || abs(sp.b - LINE_MARK) < %(MARK_TOL)s) {
        gl_FragColor = col;
        return;
    }
    vec3 N = normalize(hdN);
    if (!gl_FrontFacing) N = -N;
    vec3 V;
    mat4 P = gl_ProjectionMatrix;
    if (P[3][3] > 0.5) {                        // orthographic: a virtual 30-degree eye for the shading only
        float zNear = (-1.0 - P[3][2]) / P[2][2];
        float halfH = 1.0 / P[1][1];
        vec3 eye = vec3(-P[3][0] / P[0][0], -P[3][1] / P[1][1], zNear + halfH / 0.267949);
        V = normalize(eye - hdP);
    } else {
        V = normalize(-hdP);
    }
    float NoV = max(dot(N, V), 0.001);
    vec2 mr = abs(sp.b - MARK) < %(MARK_TOL)s ? sp.rg : DEFAULT_MR;
    float metal = clamp(mr.x, 0.0, 1.0);
    float rough = clamp(mr.y, 0.04, 1.0);
    float a = rough * rough;
    vec3 base = toLinear(col.rgb);
    vec3 F0 = mix(vec3(0.04), base, metal);
    vec3 diff = base * (1.0 - metal);
    vec3 Lo = directLight(N, V, KEY_DIR, KEY_E, diff, F0, a, rough, NoV)
            + directLight(N, V, FILL_DIR, FILL_E, diff, F0, a, rough, NoV);
    vec3 R = reflect(-V, N);                    // the studio is in camera space, as N, V and R are
    vec2 AB = envBRDF(rough, NoV);
    Lo += ENV_I * (diff * irradiance(N) / PI + envSpecular(R, a, NoV) * (F0 * AB.x + AB.y));
    Lo += toLinear(gl_FrontMaterial.emission.rgb);
    gl_FragColor = vec4(toSrgb(neutral(Lo * EXPOSURE)), col.a);
}
"""


def _f(v):
    return "%.6f" % float(v)


def _v3(v):
    return ", ".join(_f(c) for c in v)


def fragment_source(coeffs=None):
    c = coeffs or sh9()
    L00, L1m1, L10, L11, L2m2, L2m1, L20, L21, L22 = c
    c1, c2, c3, c4, c5 = SH_C

    def comb(fn):
        return tuple(fn(k) for k in range(3))

    sh = {
        "SH_A": comb(lambda k: c1 * L22[k]),
        "SH_B": comb(lambda k: c3 * L20[k]),
        "SH_C0": comb(lambda k: c4 * L00[k] - c5 * L20[k]),
        "SH_D": comb(lambda k: 2.0 * c1 * L2m2[k]),
        "SH_E": comb(lambda k: 2.0 * c1 * L21[k]),
        "SH_F": comb(lambda k: 2.0 * c1 * L2m1[k]),
        "SH_G": comb(lambda k: 2.0 * c2 * L11[k]),
        "SH_H": comb(lambda k: 2.0 * c2 * L1m1[k]),
        "SH_I": comb(lambda k: 2.0 * c2 * L10[k]),
    }
    sh_const = "\n".join("const vec3 %s = vec3(%s);" % (k, _v3(v)) for k, v in sh.items())
    sg_const, sg_sum = [], []
    for i, (direction, lam, colour) in enumerate(SOFTBOXES):
        sg_const.append("const vec3 SG%d_DIR = vec3(%s);" % (i, _v3(_norm(direction))))
        sg_const.append("const vec3 SG%d_COL = vec3(%s);" % (i, _v3(colour)))
        sg_const.append("const float SG%d_LAM = %s;" % (i, _f(lam)))
        sg_sum.append("    c += SG%d_COL * sg(SG%d_DIR, SG%d_LAM, lamR, r);" % (i, i, i))
    return FRAGMENT % {
        "MARK": _f(MARK), "MARK_TOL": _f(MARK_TOLERANCE), "LINE_MARK": _f(LINE_MARK),
        "KEY_DIR": _v3(_norm(KEY[0])), "FILL_DIR": _v3(_norm(FILL[0])), "KEY_E": _f(KEY[1]), "FILL_E": _f(FILL[1]),
        "ENV_I": _f(ENV_INTENSITY), "EXPOSURE": _f(EXPOSURE),
        "GROUND": _v3(GROUND), "HORIZON": _v3(HORIZON), "SKY": _v3(SKY),
        "SH_CONST": sh_const, "SG_CONST": "\n".join(sg_const), "SG_SUM": "\n".join(sg_sum),
        "DEFAULT_MR": "%s, %s" % (_f(CLASSES[DEFAULT_CLASS][0]), _f(CLASSES[DEFAULT_CLASS][1])),
    }


SHARP, SMOOTH, SEAM = 0, 1, 2
SMOOTH_ANGLE = 12.0

TANGENT_EDGES = ("Visible", "Faint", "Hidden")
EDGE_RGB = (0x15 / 255.0, 0x15 / 255.0, 0x1A / 255.0)
EDGE_ALPHA = {"sharp": 0.42, "Visible": 0.42, "Faint": 0.10, "Hidden": 0.0}
SEAM_ALPHA = {"Visible": 0.10, "Faint": 0.0, "Hidden": 0.0}
EDGE_WIDTH = 1.0


def edge_classes(shape, angle_deg=SMOOTH_ANGLE, budget_s=None, state=None):
    import time
    t0 = time.perf_counter()

    def over():
        return budget_s is not None and time.perf_counter() - t0 > budget_s
    if state is None:
        edges = shape.Edges
        index = {}
        for i, e in enumerate(edges):
            index.setdefault(e.hashCode(), i)
        state = {"edges": edges, "index": index, "faces": shape.Faces, "owners": [[] for _ in edges],
                 "face": 0, "out": [], "planes": {}, "cos": math.cos(math.radians(angle_deg))}
        if over():
            return None, state
    edges, faces, owners, out = state["edges"], state["faces"], state["owners"], state["out"]
    index, planes = state["index"], state["planes"]
    while state["face"] < len(faces):
        fi = state["face"]
        for e in faces[fi].Edges:
            j = index.get(e.hashCode())
            if j is not None:
                owners[j].append(fi)
        state["face"] = fi + 1
        if over():
            return None, state
    while len(out) < len(edges):
        i = len(out)
        o = owners[i]
        if len(o) == 1:
            try:
                out.append(SEAM if edges[i].isSeam(faces[o[0]]) else SHARP)
            except Exception:
                out.append(SHARP)
        elif len(o) < 2:
            out.append(SHARP)
        elif all(fi == o[0] for fi in o):
            out.append(SEAM)
        else:
            try:
                e = edges[i]
                p = e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))
                na = _face_normal(faces, o[0], p, planes)
                nb = _face_normal(faces, o[1], p, planes)
                out.append(SMOOTH if na.dot(nb) >= state["cos"] else SHARP)
            except Exception:
                out.append(SHARP)
        if over() and len(out) < len(edges):
            return None, state
    return list(out), None


def _face_normal(faces, fi, p, planes):
    if fi in planes:
        return planes[fi]
    f = faces[fi]
    surface = f.Surface
    if type(surface).__name__ == "Plane":
        u0, u1, v0, v1 = f.ParameterRange
        n = f.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
        planes[fi] = n
        return n
    u, v = f.Surface.parameter(p)
    return f.normalAt(u, v)


def edge_style(classes, tangent="Faint", rgb=EDGE_RGB):
    alpha = {SHARP: EDGE_ALPHA["sharp"], SMOOTH: EDGE_ALPHA.get(tangent, EDGE_ALPHA["Faint"]),
             SEAM: SEAM_ALPHA.get(tangent, 0.0)}
    colours = [tuple(rgb)] * len(classes)
    transparencies = [1.0 - alpha[c] for c in classes]
    return colours, transparencies
