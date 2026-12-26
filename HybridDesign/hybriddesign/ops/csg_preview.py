# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The geometry of the GPU Boolean preview (gui/gpu_csg.py): pure numpy, no FreeCAD, Qt or Coin."""
import math

TOOL_ID = 0
EPS_REL = 1.0e-4

GROW_REL = 1.0e-5


def weld(points, triangles):
    from hybriddesign.ops import section_fast
    return section_fast.weld(points, triangles)


def closed_oriented(triangles):
    import numpy as np
    tri = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(tri):
        return False
    a = tri.ravel()
    b = tri[:, [1, 2, 0]].ravel()
    n = int(max(a.max(), b.max())) + 1
    directed = a * n + b
    if len(np.unique(directed)) != len(directed):
        return False
    reverse = b * n + a
    return bool(np.all(np.isin(reverse, directed, assume_unique=False)))


def signed_volume(points, triangles):
    import numpy as np
    p = np.asarray(points, dtype=np.float64)
    t = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(t):
        return 0.0
    a, b, c = p[t[:, 0]], p[t[:, 1]], p[t[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def orient_outward(points, triangles):
    import numpy as np
    t = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if signed_volume(points, t) < 0.0:
        t = t[:, [0, 2, 1]]
    return t


def boundary_edges(triangles):
    import numpy as np
    tri = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    a = tri.ravel()
    b = tri[:, [1, 2, 0]].ravel()
    n = int(max(a.max(), b.max())) + 1 if len(a) else 1
    directed = a * n + b
    reverse = b * n + a
    lone = ~np.isin(reverse, directed)
    return np.stack([a[lone], b[lone]], axis=1)


def prism_mesh(points, triangles, forward):
    import numpy as np
    p = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    tri = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    f = np.asarray(forward, dtype=np.float64).reshape(3)
    f = f / max(np.linalg.norm(f), 1e-300)
    if not len(tri):
        return p[:0], np.zeros(0, np.float32), tri[:0], False

    a, b, c = p[tri[:, 0]], p[tri[:, 1]], p[tri[:, 2]]
    normals = np.cross(b - a, c - a)
    flip = normals @ f < 0.0
    tri = tri.copy()
    tri[flip] = tri[flip][:, [0, 2, 1]]
    edges = boundary_edges(tri)

    ok = len(edges) >= 3 and np.array_equal(np.sort(edges[:, 0]), np.sort(edges[:, 1])) and \
        len(np.unique(edges[:, 0])) == len(edges)
    n = len(p)
    base = np.concatenate([p, p])
    t = np.concatenate([np.zeros(n, np.float32), np.ones(n, np.float32)])
    end_cap = tri + n
    start_cap = tri[:, [0, 2, 1]]
    ea, eb = edges[:, 0], edges[:, 1]

    walls = np.concatenate([np.stack([ea, eb, eb + n], axis=1), np.stack([ea, eb + n, ea + n], axis=1)])
    return base, t, np.concatenate([end_cap, start_cap, walls]).astype(np.int64), bool(ok)


def sweep_positions(base, t, forward, ahead, behind):
    import numpy as np
    f = np.asarray(forward, dtype=np.float64).reshape(1, 3)
    along = np.where(np.asarray(t) > 0.5, float(ahead), -float(behind)).reshape(-1, 1)
    return np.asarray(base, dtype=np.float64) + f * along


def clip_span(corners, point, forward, ahead, behind, margin):
    import numpy as np
    c = np.asarray(corners, dtype=np.float64).reshape(-1, 3)
    if not len(c):
        return ahead, behind
    s = (c - np.asarray(point, dtype=np.float64).reshape(1, 3)) @ np.asarray(forward, dtype=np.float64).reshape(3)
    hi, lo = float(s.max()), float(s.min())
    a = min(float(ahead), max(hi, 0.0) + margin)
    b = min(float(behind), max(-lo, 0.0) + margin)
    return a, b


def box_corners(boxes):
    import numpy as np
    out = []
    for x0, y0, z0, x1, y1, z1 in boxes:
        for x in (x0, x1):
            for y in (y0, y1):
                for z in (z0, z1):
                    out.append((x, y, z))
    return np.asarray(out, dtype=np.float64).reshape(-1, 3)


def transform_corners(corners, matrix):
    import numpy as np
    m = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    c = np.asarray(corners, dtype=np.float64).reshape(-1, 3)
    return c @ m[:3, :3].T + m[:3, 3]


def screen_rect(corners, mvp, viewport, pad=2):
    import numpy as np
    vx, vy, vw, vh = [int(v) for v in viewport]
    c = np.asarray(corners, dtype=np.float64).reshape(-1, 3)
    if not len(c) or vw <= 0 or vh <= 0:
        return None
    h = np.concatenate([c, np.ones((len(c), 1))], axis=1) @ np.asarray(mvp, dtype=np.float64).reshape(4, 4).T
    w = h[:, 3]
    if np.any(w <= 1e-9):
        return (vx, vy, vw, vh)
    ndc = h[:, :2] / w[:, None]
    x0 = vx + (ndc[:, 0].min() * 0.5 + 0.5) * vw - pad
    x1 = vx + (ndc[:, 0].max() * 0.5 + 0.5) * vw + pad
    y0 = vy + (ndc[:, 1].min() * 0.5 + 0.5) * vh - pad
    y1 = vy + (ndc[:, 1].max() * 0.5 + 0.5) * vh + pad
    x0, y0 = max(int(math.floor(x0)), vx), max(int(math.floor(y0)), vy)
    x1, y1 = min(int(math.ceil(x1)), vx + vw), min(int(math.ceil(y1)), vy + vh)
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1 - x0, y1 - y0)


STRIDE = 13


def interleave(positions, normals=None, sweep=None, miters=None, colors=None):
    import numpy as np
    p = np.asarray(positions, dtype=np.float32).reshape(-1, 3)
    out = np.zeros((len(p), STRIDE), dtype=np.float32)
    out[:, :3] = p
    if normals is not None:
        n = np.asarray(normals, dtype=np.float32).reshape(-1, 3)
        if len(n) == len(p):
            out[:, 3:6] = n
    out[:, 6] = -1.0 if sweep is None else np.asarray(sweep, dtype=np.float32).reshape(-1)
    if miters is not None:
        out[:, 7:10] = np.asarray(miters, dtype=np.float32).reshape(-1, 3)
    if colors is not None:
        c = np.asarray(colors, dtype=np.float32)
        out[:, 10:13] = c.reshape(-1, 3) if c.size == 3 * len(p) else c.reshape(1, 3)
    return np.ascontiguousarray(out)


def outline_miters(points, triangles, forward, corners=None):
    import numpy as np
    p = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    tri = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    f = np.asarray(forward, dtype=np.float64).reshape(3)
    f = f / max(np.linalg.norm(f), 1e-300)
    a, b, c = p[tri[:, 0]], p[tri[:, 1]], p[tri[:, 2]]
    flip = np.cross(b - a, c - a) @ f < 0.0
    tri = tri.copy()
    tri[flip] = tri[flip][:, [0, 2, 1]]
    edges = boundary_edges(tri)
    out = np.zeros_like(p)
    if not len(edges):
        return out
    d = p[edges[:, 1]] - p[edges[:, 0]]
    n = np.cross(d, f)
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    incoming = {int(e[1]): k for k, e in enumerate(edges)}
    outgoing = {int(e[0]): k for k, e in enumerate(edges)}
    for v in set(incoming) & set(outgoing):
        n1, n2 = n[incoming[v]], n[outgoing[v]]
        if corners is not None and (not corners[v] or float(n1 @ n2) > 0.8):
            m = n1 + n2
            out[v] = m / max(np.linalg.norm(m), 1e-300)
            continue
        s = 1.0 + float(n1 @ n2)
        out[v] = (n1 + n2) / max(s, 0.2)
    return out


def profile_segments(points, triangles, forward):
    import numpy as np
    p = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    f = np.asarray(forward, dtype=np.float64).reshape(3)
    f = f / max(np.linalg.norm(f), 1e-300)
    helper = np.array([1.0, 0.0, 0.0]) if abs(f[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(f, helper)
    u /= np.linalg.norm(u)
    v = np.cross(f, u)
    origin = p.mean(axis=0) if len(p) else np.zeros(3)
    e = boundary_edges(triangles)
    q = np.stack([(p - origin) @ u, (p - origin) @ v], axis=1)
    segs = np.concatenate([q[e[:, 0]], q[e[:, 1]]], axis=1).astype(np.float32)
    return origin, u, v, segs


def inside_profile(segments, xy):
    import numpy as np
    s = np.asarray(segments, dtype=np.float64).reshape(-1, 4)
    pts = np.asarray(xy, dtype=np.float64).reshape(-1, 2)
    out = np.zeros(len(pts), dtype=bool)
    for x0, y0, x1, y1 in s:
        y = pts[:, 1]
        cond = (y0 > y) != (y1 > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            xc = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
        out ^= cond & (pts[:, 0] < xc)
    return out


VERTEX = """#version 330
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNrm;
layout(location = 2) in float aT;
layout(location = 3) in vec3 aMiter;
layout(location = 4) in vec3 aCol;
uniform mat4 uMVP;
uniform mat4 uMV;
uniform vec3 uFwd;
uniform float uAhead;
uniform float uBehind;
uniform float uTan;            // tan(taper) on the +forward side: > 0 the outline grows with depth, < 0 it shrinks
uniform float uTan2;           // the same on the -forward side
uniform mat4 uModel;           // the part's file world -> the profile's world (the tool: identity)
uniform float uGrow;           // the tool's outline moved out by this (a wall ON a part's face must take that face)
out vec3 vN;
out vec3 vEye;
out vec3 vCol;
out vec3 vProf;
invariant gl_Position;
void main() {
    vec3 p = aPos;
    if (aT >= 0.0) {
        float s = aT > 0.5 ? uAhead : -uBehind;
        p += uFwd * s + aMiter * (abs(s) * (aT > 0.5 ? uTan : uTan2) + uGrow);
    }
    gl_Position = uMVP * vec4(p, 1.0);
    vEye = (uMV * vec4(p, 1.0)).xyz;
    vN = mat3(uMV) * aNrm;
    vCol = aCol;
    vProf = (uModel * vec4(p, 1.0)).xyz;
}
"""


_COMMON = """
uniform int uNClip;
uniform vec4 uClip[8];          // the enabled GL clip planes, in eye coordinates (glGetClipPlane)
uniform int uLook;              // 0 classic (FreeCAD's fixed-function light), 1 the Realistic look
uniform int uNHi;               // FreeCAD's preselection / selection on this part: triangles [x, x + y) in colour z
uniform ivec3 uHi[8];
uniform vec3 uHiCol[4];
int highlight() {               // the colour index of the triangle being drawn, -1 none
    int tri = gl_PrimitiveID;
    int found = -1;
    for (int i = 0; i < 8; ++i) {
        if (i >= uNHi) break;
        if (tri >= uHi[i].x && tri < uHi[i].x + uHi[i].y) found = uHi[i].z;    // the last one wins (preselection)
    }
    return found;
}
uniform mat4 uProj;
bool clippedAway(vec3 eye) {
    for (int i = 0; i < 8; ++i) {
        if (i >= uNClip) break;
        if (dot(uClip[i], vec4(eye, 1.0)) < 0.0) return true;
    }
    return false;
}
vec3 faceNormal(vec3 n, vec3 eye) {
    vec3 f = normalize(cross(dFdx(eye), dFdy(eye)));
    if (dot(n, n) > 1e-12) {
        n = normalize(n);
        if (dot(n, f) < 0.0) n = -n;     // a smooth normal on the side the face is seen from
        return n;
    }
    return f;
}
vec3 viewDir(vec3 P) {
    if (uProj[3][3] > 0.5) {             // orthographic: the Realistic look's virtual 30-degree eye (ops/pbr.py)
        float zNear = (-1.0 - uProj[3][2]) / uProj[2][2];
        float halfH = 1.0 / uProj[1][1];
        vec3 eye = vec3(-uProj[3][0] / uProj[0][0], -uProj[3][1] / uProj[1][1], zNear + halfH / 0.267949);
        return normalize(eye - P);
    }
    return normalize(-P);
}
%(PBR)s
// FreeCAD's classic picture: Coin's fixed-function light with THE lights FreeCAD has on at that moment (its head,
// back and fill lights, read from the GL state: eye-space directions, colours), two-sided, the part's material
uniform int uNLight;
uniform vec4 uLightPos[8];      // eye space; w = 0 a directional light
uniform vec3 uLightDif[8];
uniform vec3 uLightSpe[8];
uniform vec3 uAmbient;          // the light model's ambient plus every light's own
vec3 classicShade(vec3 n, vec3 dif, vec3 amb, vec3 spe, vec3 emi, float shin) {
    vec3 c = emi + amb * uAmbient;
    vec3 v = vec3(0.0, 0.0, 1.0);    // a viewer at infinity (Coin's default)
    for (int i = 0; i < 8; ++i) {
        if (i >= uNLight) break;
        vec3 L = normalize(uLightPos[i].xyz);
        float nl = dot(n, L);
        if (nl <= 0.0) continue;
        vec3 h = normalize(L + v);
        c += dif * uLightDif[i] * nl + spe * uLightSpe[i] * pow(max(dot(n, h), 0.0), max(shin * 128.0, 1.0));
    }
    return clamp(c, 0.0, 1.0);
}
vec3 shade(vec3 n, vec3 P, vec3 dif, vec4 m0, vec4 m1, vec4 m2) {
    // m0 = ambient rgb, shininess; m1 = specular rgb, metalness; m2 = emission rgb, roughness
    if (uLook == 1) return realisticShade(n, P, dif, vec2(m1.a, m2.a), m2.rgb);
    return classicShade(n, dif, m0.rgb, m1.rgb, m2.rgb, m0.a);
}
"""


def _pbr_functions():
    from hybriddesign.ops import pbr
    src = pbr.fragment_source()
    body = src[src.index("const float PI"):src.index("void main()")]
    return body + """
vec3 realisticShade(vec3 N, vec3 P, vec3 baseSrgb, vec2 mr, vec3 emi) {
    vec3 V = viewDir(P);
    if (dot(N, V) < 0.0) N = -N;
    float NoV = max(dot(N, V), 0.001);
    float metal = clamp(mr.x, 0.0, 1.0);
    float rough = clamp(mr.y, 0.04, 1.0);
    float a = rough * rough;
    vec3 base = toLinear(baseSrgb);
    vec3 F0 = mix(vec3(0.04), base, metal);
    vec3 diff = base * (1.0 - metal);
    vec3 Lo = directLight(N, V, KEY_DIR, KEY_E, diff, F0, a, rough, NoV)
            + directLight(N, V, FILL_DIR, FILL_E, diff, F0, a, rough, NoV);
    vec3 R = reflect(-V, N);
    vec2 AB = envBRDF(rough, NoV);
    Lo += ENV_I * (diff * irradiance(N) / PI + envSpecular(R, a, NoV) * (F0 * AB.x + AB.y));
    Lo += toLinear(emi);
    return toSrgb(neutral(Lo * EXPOSURE));
}
"""


def common_source():
    return _COMMON % {"PBR": _pbr_functions()}


PLAIN = """#version 330
in vec3 vN;
in vec3 vEye;
in vec3 vCol;
uniform vec4 uRect;      // window pixels x0 y0 x1 y1 where the layered passes draw; uRectOn 0: none
uniform float uRectOn;
uniform vec4 uM0;
uniform vec4 uM1;
uniform vec4 uM2;
layout(location = 0) out vec4 oColor;
%(COMMON)s
void main() {
    vec3 n = faceNormal(vN, vEye);      // derivatives first: after a discard they are undefined in the 2x2 quad
    if (clippedAway(vEye)) discard;
    if (uRectOn > 0.5 && gl_FragCoord.x >= uRect.x && gl_FragCoord.y >= uRect.y
            && gl_FragCoord.x < uRect.z && gl_FragCoord.y < uRect.w) discard;
    int hi = highlight();
    // FreeCAD draws a preselected or selected face in its colour, unlit (SoBrepFaceSet, BASE_COLOR)
    oColor = vec4(hi >= 0 ? uHiCol[hi] : shade(n, vEye, vCol, uM0, uM1, uM2), 1.0);
}
"""


PEEL = """#version 330
in vec3 vN;
in vec3 vEye;
in vec3 vCol;
in vec3 vProf;
uniform sampler2D uPrev;       // depth of the previous layer (all 0: the first layer)
uniform sampler2D uDone;       // depth of the result so far (< 1: this pixel is resolved)
uniform sampler2D uSdf;        // the outline's signed distance in its plane (inside > 0) at the texel centres of uSdfBox
uniform vec4 uSdfBox;          // x0 y0 x1 y1 of the sampled area in the profile's plane
uniform vec4 uOutBox;          // x0 y0 x1 y1 of the outline itself
uniform float uSdfErr;         // what the interpolation between texel centres may be off by (a texel's diagonal)
uniform vec3 uO;
uniform vec3 uU;
uniform vec3 uV;
uniform vec3 uFwd;
uniform float uAhead;
uniform float uBehind;
uniform float uTan;
uniform float uTan2;
uniform int uCull;             // 0 none, 1 drop parts inside the tool (cut, join), 2 drop parts outside (intersect)
uniform float uGrow;
uniform float uMargin;
uniform float uEps;
uniform float uId;
layout(location = 0) out vec4 oNI;
layout(location = 1) out vec4 oCol;
%(COMMON)s
vec2 profileDistance(vec2 q) {  // bounds (low, high) of the outline's signed distance at q (inside > 0)
    vec2 res = vec2(textureSize(uSdf, 0));
    vec2 size = uSdfBox.zw - uSdfBox.xy;
    vec2 f = (q - uSdfBox.xy) / size * res - 0.5;               // in texel centres
    if (any(lessThan(f, vec2(0.0))) || any(greaterThan(f, res - 1.0))) {
        // beyond the sampled area: outside the outline at least as far as outside its bounds
        vec2 o = max(max(uOutBox.xy - q, q - uOutBox.zw), 0.0);
        return vec2(-1e30, -length(o));
    }
    ivec2 i = ivec2(min(floor(f), res - 2.0));
    vec2 w = f - vec2(i);
    float a = texelFetch(uSdf, i, 0).r;
    float b = texelFetch(uSdf, i + ivec2(1, 0), 0).r;
    float c = texelFetch(uSdf, i + ivec2(0, 1), 0).r;
    float d = texelFetch(uSdf, i + ivec2(1, 1), 0).r;
    float v = mix(mix(a, b, w.x), mix(c, d, w.x), w.y);
    return vec2(v - uSdfErr, v + uSdfErr);
}
vec2 insideness(vec3 pp) {     // bounds of how far inside the tool pp is (< 0: outside by that much)
    vec3 d = pp - uO;
    float t = dot(d, uFwd);
    vec2 sd = profileDistance(vec2(dot(d, uU), dot(d, uV)));
    float grow = abs(t) * (t > 0.0 ? uTan : uTan2) + uGrow;
    float ends = min(t + uBehind, uAhead - t);
    return vec2(min(sd.x + grow, ends), min(sd.y + grow, ends));
}
void main() {
    vec3 n = faceNormal(vN, vEye);
    if (clippedAway(vEye)) discard;
    if (uCull > 0 && uId > 0.5) {
        vec2 k = insideness(vProf);
        if ((uCull == 1 && k.x > uMargin) || (uCull == 2 && k.y < -uMargin)) discard;
    }
    ivec2 px = ivec2(gl_FragCoord.xy);
    if (texelFetch(uDone, px, 0).r < 1.0) discard;
    if (gl_FragCoord.z <= texelFetch(uPrev, px, 0).r + uEps) discard;
    oNI = vec4(n, uId);
    int hi = highlight();
    oCol = hi >= 0 ? vec4(uHiCol[hi], 0.0) : vec4(vCol, 1.0);     // alpha 0: a highlight colour, drawn unlit
}
"""


OPEN = """#version 330
uniform sampler2D uPrev;
uniform sampler2D uDone;
uniform int uFirst;            // 1 the first layer (the previous depth is all 0)
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy);
    float prev = texelFetch(uPrev, px, 0).r;
    // after the first layer a previous depth of 0 is a pixel closed before (its layer started at 0), 1 one whose last
    // layer found nothing: both stay closed
    bool open = texelFetch(uDone, px, 0).r >= 1.0 && prev < 1.0 && (uFirst == 1 || prev > 0.0);
    gl_FragDepth = open ? 1.0 : 0.0;
}
"""


SDF = """#version 330
uniform sampler2D uSeg;        // N x 1 RGBA32F: x0 y0 x1 y1 of the outline in its plane
uniform int uNSeg;
uniform float uSegW;
uniform vec4 uSdfBox;
uniform vec2 uRes;
layout(location = 0) out vec4 oD;
void main() {
    vec2 q = uSdfBox.xy + gl_FragCoord.xy / uRes * (uSdfBox.zw - uSdfBox.xy);
    bool inside = false;
    float dist = 1e30;
    for (int i = 0; i < 65536; ++i) {
        if (i >= uNSeg) break;
        vec4 s = texelFetch(uSeg, ivec2(i, 0), 0);
        if ((s.y > q.y) != (s.w > q.y)) {
            float xc = s.x + (q.y - s.y) * (s.z - s.x) / (s.w - s.y);
            if (q.x < xc) inside = !inside;
        }
        vec2 ab = s.zw - s.xy;
        float h = clamp(dot(q - s.xy, ab) / max(dot(ab, ab), 1e-30), 0.0, 1.0);
        dist = min(dist, length(q - s.xy - ab * h));
    }
    oD = vec4(inside ? dist : -dist, 0.0, 0.0, 1.0);
}
"""


COUNT = """#version 330
uniform float uTool;
uniform float uFlip;
layout(location = 0) out vec4 oC;
void main() {
    float s = (gl_FrontFacing ? 1.0 : -1.0) * uFlip;
    oC = uTool > 0.5 ? vec4(0.0, s, 0.0, 0.0) : vec4(s, 0.0, 0.0, 0.0);
}
"""

FULLSCREEN = """#version 330
const vec2 corner[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
void main() { gl_Position = vec4(corner[gl_VertexID], 0.0, 1.0); }
"""


RESOLVE = """#version 330
uniform sampler2D uNI;
uniform sampler2D uDepth;
uniform sampler2D uCount;
uniform sampler2D uMat;        // N x 3: the material of part id i in column i (id 0: the tool), rows m0 m1 m2
uniform sampler2D uCol;
uniform int uOp;               // 0 cut, 1 join, 2 intersect, 3 off
uniform vec3 uToolColor;
uniform mat4 uInvProj;
uniform vec2 uSize;
layout(location = 0) out vec4 oColor;
%(COMMON)s
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy);
    vec4 ni = texelFetch(uNI, px, 0);
    if (ni.w < -0.5) discard;
    vec2 c = texelFetch(uCount, px, 0).rg;
    bool tool = ni.w < 0.5;
    bool inParts = c.r > 0.5;
    bool inTool = c.g > 0.5;
    bool ok;
    if (uOp == 0) ok = tool ? inParts : !inTool;
    else if (uOp == 1) ok = tool ? !inParts : !inTool;
    else if (uOp == 2) ok = tool ? inParts : inTool;
    else ok = !tool;
    if (!ok) discard;
    float d = texelFetch(uDepth, px, 0).r;
    vec4 ndc = vec4(gl_FragCoord.xy / uSize * 2.0 - 1.0, d * 2.0 - 1.0, 1.0);
    vec4 e = uInvProj * ndc;
    vec3 P = e.xyz / e.w;
    int id = int(ni.w + 0.5);
    vec4 m0 = texelFetch(uMat, ivec2(id, 0), 0);
    vec4 m1 = texelFetch(uMat, ivec2(id, 1), 0);
    vec4 m2 = texelFetch(uMat, ivec2(id, 2), 0);
    vec4 col = texelFetch(uCol, px, 0);
    vec3 base = tool ? uToolColor : col.rgb;
    vec3 lit = (!tool && col.a < 0.5) ? col.rgb : shade(normalize(ni.xyz), P, base, m0, m1, m2);
    // alpha tells the compose pass what the pixel shows: 1 a part's face, 0.5 a wall of the tool
    oColor = vec4(lit, tool ? 0.5 : 1.0);
    gl_FragDepth = d;
}
"""


COMPOSE = """#version 330
uniform sampler2D uColor;
uniform sampler2D uDepth;
uniform vec2 uOrigin;          // the window viewport's origin: texel = window pixel - origin
uniform vec4 uEdge;            // rgb, strength of the line drawn where the cut's walls meet a part's face
uniform ivec2 uSize;
layout(location = 0) out vec4 oColor;
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy - uOrigin);
    float d = texelFetch(uDepth, px, 0).r;
    if (d >= 1.0) discard;
    vec4 c = texelFetch(uColor, px, 0);
    // the new edges of the cut, one pixel wide: a wall pixel next to a face pixel
    if (c.a < 0.75) {
        bool edge = false;
        for (int k = 0; k < 4; ++k) {
            ivec2 q = px + ivec2(k == 0 ? 1 : (k == 1 ? -1 : 0), k == 2 ? 1 : (k == 3 ? -1 : 0));
            q = clamp(q, ivec2(0), uSize - 1);
            vec4 n = texelFetch(uColor, q, 0);
            if (n.a > 0.75 && texelFetch(uDepth, q, 0).r < 1.0) edge = true;
        }
        if (edge) c.rgb = mix(c.rgb, uEdge.rgb, uEdge.a);
    }
    oColor = vec4(c.rgb, 1.0);
    gl_FragDepth = d;
}
"""

def sources():
    common = common_source()
    fill = {"COMMON": common}
    return {
        "plain": (VERTEX, PLAIN % fill),
        "peel": (VERTEX, PEEL % fill),
        "count": (VERTEX, COUNT),
        "open": (FULLSCREEN, OPEN),
        "sdf": (FULLSCREEN, SDF),
        "resolve": (FULLSCREEN, RESOLVE % fill),
        "compose": (FULLSCREEN, COMPOSE),
    }


OPS = {"cut": 0, "join": 1, "intersect": 2, "off": 3}


EDGE_VERTEX = """#version 120
uniform mat4 uObjToProfile;
varying vec3 vP;
void main() {
    vec4 pe = gl_ModelViewMatrix * gl_Vertex;
    gl_ClipVertex = pe;
    gl_Position = gl_ProjectionMatrix * pe;
    gl_FrontColor = gl_Color;
    gl_BackColor = gl_Color;
    vP = (uObjToProfile * gl_Vertex).xyz;
}
"""

EDGE_FRAGMENT = """#version 120
uniform sampler2D uSeg;        // N x 1 RGBA32F: x0 y0 x1 y1 of the profile's outline in its plane
uniform int uNSeg;
uniform vec3 uO;
uniform vec3 uU;
uniform vec3 uV;
uniform vec3 uF;
uniform float uAhead;
uniform float uBehind;
uniform float uSegW;
uniform float uTan;
uniform float uTan2;
uniform float uGrow;
varying vec3 vP;
void main() {
    vec3 d = vP - uO;
    float t = dot(d, uF);
    if (t > -uBehind && t < uAhead) {
        vec2 q = vec2(dot(d, uU), dot(d, uV));
        bool inside = false;
        float dist = 1e30;
        for (int i = 0; i < 4096; ++i) {
            if (i >= uNSeg) break;
            vec4 s = texture2D(uSeg, vec2((float(i) + 0.5) / uSegW, 0.5));
            if ((s.y > q.y) != (s.w > q.y)) {
                float xc = s.x + (q.y - s.y) * (s.z - s.x) / (s.w - s.y);
                if (q.x < xc) inside = !inside;
            }
            vec2 ab = s.zw - s.xy;
            float h = clamp(dot(q - s.xy, ab) / max(dot(ab, ab), 1e-30), 0.0, 1.0);
            dist = min(dist, length(q - s.xy - ab * h));
        }
        float grow = abs(t) * (t > 0.0 ? uTan : uTan2) + uGrow;          // a taper moves the outline outward (> 0) or inward (< 0) with depth
        bool cut = grow >= 0.0 ? (inside || dist < grow) : (inside && dist > -grow);
        if (cut) discard;
    }
    gl_FragColor = gl_Color;
}
"""
