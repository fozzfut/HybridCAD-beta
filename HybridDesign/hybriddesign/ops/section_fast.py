# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The fast section cap: the plane's cut through the triangle mesh the 3D view already draws."""
import ctypes
import ctypes.util
import os


def weld(points, triangles):
    import numpy as np
    points = np.asarray(points)
    single = points.dtype == np.float32
    points = np.ascontiguousarray(points, dtype=np.float32 if single else np.float64).reshape(-1, 3)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(points) or not len(triangles):
        return points[:0].astype(np.float64), triangles[:0]

    points = points + points.dtype.type(0.0)
    if single:
        bits = points.view(np.uint32).astype(np.uint64)
        high = (bits[:, 0] << np.uint64(32)) | bits[:, 1]
        low = bits[:, 2]
        order = np.lexsort((low, high))
        fresh = np.ones(len(order), dtype=bool)
        fresh[1:] = (high[order][1:] != high[order][:-1]) | (low[order][1:] != low[order][:-1])
        group = np.cumsum(fresh) - 1
        inverse = np.empty(len(order), dtype=np.int64)
        inverse[order] = group
        first = order[fresh]
    else:
        rows = points.view(np.dtype((np.void, 24))).ravel()
        _unique, first, inverse = np.unique(rows, return_index=True, return_inverse=True)
    welded = inverse.reshape(-1)[triangles]
    keep = ((welded[:, 0] != welded[:, 1]) & (welded[:, 1] != welded[:, 2])
            & (welded[:, 2] != welded[:, 0]))
    return points[first].astype(np.float64), welded[keep]


def loops(points, triangles, base, normal):
    import numpy as np
    points = np.asarray(points, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int64)
    empty = (np.zeros((0, 3)), [])
    if not len(points) or not len(triangles):
        return empty
    base = np.asarray(base, dtype=np.float64)
    normal = np.asarray(normal, dtype=np.float64)
    distance = (points - base) @ normal
    positive = distance >= 0.0
    side = positive[triangles]
    count = side.sum(axis=1)
    crossing = triangles[(count == 1) | (count == 2)]
    if not len(crossing):
        return empty
    side = positive[crossing]

    start = crossing
    end = np.roll(crossing, -1, axis=1)
    start_side = side
    end_side = np.roll(side, -1, axis=1)
    leaving = start_side & ~end_side
    entering = ~start_side & end_side
    rows = np.arange(len(crossing))
    k_leave = leaving.argmax(axis=1)
    k_enter = entering.argmax(axis=1)
    n = np.int64(len(points))

    def key(k):
        a = start[rows, k]
        b = end[rows, k]
        return np.minimum(a, b) * n + np.maximum(a, b)

    tail = key(k_leave)
    head = key(k_enter)

    order = np.argsort(tail, kind="stable")
    tails = tail[order]
    if len(tails) > 1 and np.any(tails[1:] == tails[:-1]):
        return None
    heads = np.sort(head)
    if len(heads) > 1 and np.any(heads[1:] == heads[:-1]):
        return None
    if not np.array_equal(tails, heads):
        return None

    a = tails // n
    b = tails % n
    t = distance[a] / (distance[a] - distance[b])
    crossings = points[a] + (points[b] - points[a]) * t[:, None]

    following = order[np.searchsorted(tails, head)]

    rank = np.empty(len(order), dtype=np.int64)
    rank[order] = np.arange(len(order))
    out = []
    seen = np.zeros(len(order), dtype=bool)
    following = following.tolist()
    rank = rank.tolist()
    for first in range(len(order)):
        if seen[first]:
            continue
        loop = []
        current = first
        while not seen[current]:
            seen[current] = True
            loop.append(rank[current])
            current = following[current]
        if current != first:
            return None
        out.append(np.asarray(loop, dtype=np.int64))
    return crossings, out


GLU_TESS_BEGIN = 100100
GLU_TESS_VERTEX = 100101
GLU_TESS_END = 100102
GLU_TESS_ERROR = 100103
GLU_TESS_EDGE_FLAG = 100104
GLU_TESS_COMBINE = 100105
GLU_TESS_WINDING_RULE = 100140
GLU_TESS_WINDING_ODD = 100130
GLU_TESS_WINDING_NONZERO = 100131
GL_TRIANGLES = 0x0004

_GLU = []


def glu():
    if _GLU:
        return _GLU[0]
    library = None
    try:
        if os.name == "nt":
            library = ctypes.WinDLL("glu32")
        else:
            found = ctypes.util.find_library("GLU")
            library = ctypes.CDLL(found) if found else None
    except OSError:
        library = None
    if library is not None:
        try:
            library.gluNewTess.restype = ctypes.c_void_p
            library.gluNewTess.argtypes = []
            library.gluDeleteTess.argtypes = [ctypes.c_void_p]
            library.gluTessProperty.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_double]
            library.gluTessNormal.argtypes = [ctypes.c_void_p] + [ctypes.c_double] * 3
            library.gluTessCallback.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
            library.gluTessBeginPolygon.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            library.gluTessBeginContour.argtypes = [ctypes.c_void_p]
            library.gluTessVertex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            library.gluTessEndContour.argtypes = [ctypes.c_void_p]
            library.gluTessEndPolygon.argtypes = [ctypes.c_void_p]
        except AttributeError:
            library = None
    _GLU.append(library)
    return library


_FUNCTYPE = ctypes.WINFUNCTYPE if os.name == "nt" else ctypes.CFUNCTYPE
_BEGIN = _FUNCTYPE(None, ctypes.c_uint)
_VERTEX = _FUNCTYPE(None, ctypes.c_void_p)
_END = _FUNCTYPE(None)
_ERROR = _FUNCTYPE(None, ctypes.c_uint)
_EDGE = _FUNCTYPE(None, ctypes.c_ubyte)
_COMBINE = _FUNCTYPE(None, ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_void_p),
                     ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_void_p))


def fill(points2d, contours, rule="nonzero"):
    import numpy as np
    library = glu()
    if library is None:
        return None
    points2d = np.asarray(points2d, dtype=np.float64)
    coords = np.zeros((len(points2d), 3), dtype=np.float64)
    coords[:, :2] = points2d
    coords = np.ascontiguousarray(coords)
    address = coords.ctypes.data
    extra = []
    extra_coords = []
    triangles = []
    failed = []
    total = len(points2d)

    def on_vertex(data):
        triangles.append(int(data) - 1)

    def on_error(code):
        failed.append(int(code))

    def on_combine(position, _data, _weight, out):
        index = total + len(extra)
        extra.append((position[0], position[1]))
        out[0] = ctypes.c_void_p(index + 1)

    callbacks = [_BEGIN(lambda kind: None), _VERTEX(on_vertex), _END(lambda: None),
                 _ERROR(on_error), _EDGE(lambda flag: None), _COMBINE(on_combine)]
    tess = library.gluNewTess()
    if not tess:
        return None
    try:
        for which, function in zip((GLU_TESS_BEGIN, GLU_TESS_VERTEX, GLU_TESS_END, GLU_TESS_ERROR,
                                    GLU_TESS_EDGE_FLAG, GLU_TESS_COMBINE), callbacks):
            library.gluTessCallback(tess, which, ctypes.cast(function, ctypes.c_void_p))
        library.gluTessProperty(tess, GLU_TESS_WINDING_RULE,
                                GLU_TESS_WINDING_NONZERO if rule == "nonzero" else GLU_TESS_WINDING_ODD)
        library.gluTessNormal(tess, 0.0, 0.0, 1.0)
        library.gluTessBeginPolygon(tess, None)
        for contour in contours:
            library.gluTessBeginContour(tess)
            for index in contour.tolist() if hasattr(contour, "tolist") else contour:
                library.gluTessVertex(tess, address + 24 * index, index + 1)
            library.gluTessEndContour(tess)
        library.gluTessEndPolygon(tess)
    finally:
        library.gluDeleteTess(tess)
    del extra_coords
    if failed or len(triangles) % 3:
        return None
    if extra:
        points2d = np.vstack([points2d, np.asarray(extra, dtype=np.float64)])
    return points2d, np.asarray(triangles, dtype=np.int64).reshape(-1, 3)


def basis(normal):
    import numpy as np
    normal = np.asarray(normal, dtype=np.float64)
    normal = normal / (np.linalg.norm(normal) or 1.0)
    reference = np.array([0.0, 0.0, 1.0]) if abs(normal[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(normal, reference)
    u /= np.linalg.norm(u) or 1.0
    v = np.cross(normal, u)
    return u, v


def cut(points, triangles, base, normal, nudge=(0.0, 0.0, 0.0), rule="nonzero", welded=False):
    import numpy as np
    if not welded:
        points, triangles = weld(points, triangles)
    found = loops(points, triangles, base, normal)
    if found is None:
        return None
    crossings, contours = found
    if not contours:
        return {"points": [], "triangles": [], "outline": [], "loops": 0}
    base = np.asarray(base, dtype=np.float64)
    u, v = basis(normal)
    relative = crossings - base
    flat = np.stack([relative @ u, relative @ v], axis=1)
    filled = fill(flat, contours, rule)
    if filled is None:
        return None
    flat, tris = filled
    nudge = np.asarray(nudge, dtype=np.float64)
    world = base + flat[:, :1] * u + flat[:, 1:2] * v + nudge

    world[:len(crossings)] = crossings + nudge
    outline = []
    for contour in contours:
        ring = world[contour]
        outline.append([tuple(p) for p in np.vstack([ring, ring[:1]]).tolist()])
    return {"points": [tuple(p) for p in world.tolist()],
            "triangles": [tuple(t) for t in tris.tolist()],
            "outline": outline, "loops": len(contours)}


def area(points, triangles, normal):
    import numpy as np
    if not len(triangles):
        return 0.0
    p = np.asarray(points, dtype=np.float64)
    t = np.asarray(triangles, dtype=np.int64)
    cross = np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]])
    return float(np.abs(cross @ np.asarray(normal, dtype=np.float64)).sum() / 2.0)
