# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Section caps from the mesh on screen: milliseconds per part, in FreeCAD's own process."""
import time

import FreeCAD as App

from hybriddesign.ops import section as ops_section
from hybriddesign.ops import section_fast

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF_FAST = "SectionFastCaps"
CACHE_MAX = 256
FLOAT32_UNIT = 2.0 ** -24
VERTEX_ROUNDINGS = 16.0


HASH_PRIMES = (73856093, 19349663, 83492791)

_meshes = {}
_trusted = set()


class _Entry(object):
    __slots__ = ("signature", "identity", "mesh", "document")

    def __init__(self, signature, identity, mesh, document):
        self.signature = signature
        self.identity = identity
        self.mesh = mesh
        self.document = document


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF_FAST, True)


def available():
    try:
        import numpy
    except Exception:
        return False
    return section_fast.glu() is not None


def forget(name=None):
    if name is None:
        _meshes.clear()
        _trusted.clear()
        _found.clear()
    else:
        _meshes.pop(name, None)
        _trusted.discard(name)


def retain(documents, names):
    documents, names = set(documents), set(names)
    gone = [name for name, entry in _meshes.items() if entry.document in documents and name not in names]
    for name in gone:
        forget(name)
    return len(gone)


def renew(name, identity):
    entry = _meshes.get(name)
    if entry is None or entry.identity.same(identity):
        return False
    forget(name)
    return True


def forget_document(doc_name):
    gone = [name for name, entry in _meshes.items() if entry.document == doc_name]
    for name in gone:
        forget(name)
    _found.clear()
    return len(gone)


def trusted_mesh(name):
    if name in _trusted and name in _meshes:
        return _meshes[name].mesh is not None
    return None


def distrust():
    _trusted.clear()


def drawn_face_sets(root):
    from pivy import coin
    from pivy import _coin
    switch_type = coin.SoSwitch.getClassTypeId()
    separator_type = coin.SoSeparator.getClassTypeId()
    group_type = coin.SoGroup.getClassTypeId()
    coords_type = coin.SoCoordinate3.getClassTypeId()
    faces_type = coin.SoIndexedFaceSet.getClassTypeId()
    cast, get = coin.cast, _coin.SbPList_get
    found = []

    def walk(node, path, coords, depth):
        if node is None or depth > 64:
            return coords
        if node.isOfType(coords_type):
            return cast(node, "SoCoordinate3")
        if node.isOfType(faces_type):
            found.append((coords, cast(node, "SoIndexedFaceSet"), list(path)))
            return coords
        if not node.isOfType(group_type):
            return coords
        children = cast(node, "SoGroup").getChildren()
        count = children.getLength() if children is not None else 0
        if node.isOfType(switch_type):
            which = int(cast(node, "SoSwitch").whichChild.getValue())
            indices = range(count) if which == -3 else ([which] if 0 <= which < count else [])
        else:
            indices = range(count)
        inner = coords
        for index in indices:
            child = cast(get(children, index), "SoNode")
            inner = walk(child, path + [child], inner, depth + 1)
        return coords if node.isOfType(separator_type) else inner

    walk(root, [root], None, 0)
    return found


def drawn_matrix(path):
    import numpy as np
    from pivy import coin
    chain = coin.SoPath(path[0])
    for parent, node in zip(path, path[1:]):
        if not parent.isOfType(coin.SoGroup.getClassTypeId()) or                 coin.cast(parent, "SoGroup").findChild(node) < 0:
            raise ValueError("the drawn path is broken")
        chain.append(node)
    action = coin.SoGetMatrixAction(coin.SbViewportRegion())
    action.apply(chain)
    rows = action.getMatrix().getValue()
    return np.array([[float(rows[i][j]) for j in range(4)] for i in range(4)]).T


_found = {}
FOUND_MAX = 2048


def _nodes(obj):
    view_object = getattr(obj, "ViewObject", None)
    try:
        root = view_object.RootNode if view_object is not None else None
    except Exception:
        root = None
    if root is None:
        return None
    try:
        address, nid = int(root.this), _below_id(root)
    except Exception:
        address = nid = None
    if address is not None:
        hit = _found.get(address)
        if hit is not None and hit[0] == nid:
            return hit[1]
    answer = _walk_nodes(root)
    if address is not None:
        if len(_found) >= FOUND_MAX:
            _found.clear()
        _found[address] = (nid, answer)
    return answer


def _below_id(root):
    from pivy import coin
    from pivy import _coin
    children = root.getChildren()
    count = children.getLength() if children is not None else 0
    return tuple(int(coin.cast(_coin.SbPList_get(children, i), "SoNode").getNodeId()) for i in range(count))


def _walk_nodes(root):
    drawn = [entry for entry in drawn_face_sets(root)
             if entry[0] is not None and entry[1].coordIndex.getNum() > 0]
    if not drawn:
        return None
    out = []
    for coords, faceset, path in drawn:
        try:
            out.append((coords, faceset, drawn_matrix(path)))
        except Exception:
            return None
    return out


def _field_array(field, dtype, width, parse):
    import ctypes
    import numpy as np
    count = int(field.getNum())
    if count <= 0:
        return np.zeros((0, width) if width > 1 else (0,), dtype=np.float64 if width > 1 else np.int64)
    try:
        first = field.startEditing()

        pointer = getattr(first, "this", first)
        if type(pointer).__name__ != "SwigPyObject":
            raise TypeError("startEditing() gave no pointer here")
        kind = ctypes.c_float if dtype == "float32" else ctypes.c_int32
        raw = (kind * (count * width)).from_address(int(pointer))
        array = np.frombuffer(raw, dtype=dtype).copy()
        if width > 1:
            array = array.reshape(-1, width)
        for index in {0, count // 2, count - 1}:
            expected = parse(field.get1(index))
            got = array[index] if width > 1 else [array[index]]
            if not np.allclose(got, expected, rtol=1e-6, atol=1e-6):
                raise ValueError("the raw copy disagrees with the field at %d" % index)
        return array if width > 1 else array.astype(np.int64)
    except Exception:
        pass
    if width > 1:
        return np.array([value.getValue() for value in field.getValues()], dtype=np.float32)
    return np.asarray(field.getValues(), dtype=np.int64)


def _text(value):
    return value.getString() if hasattr(value, "getString") else str(value)


def _floats(value):
    return [float(x) for x in _text(value).replace(",", " ").split()]


def _matrix(placement):
    import numpy as np
    m = placement.toMatrix()
    rotation = np.array([[m.A11, m.A12, m.A13], [m.A21, m.A22, m.A23], [m.A31, m.A32, m.A33]])
    return rotation, np.array([m.A14, m.A24, m.A34])


def world_mesh(name, obj, trust=False):
    import numpy as np
    from hybriddesign.ops import geometry
    if trust and name in _trusted and name in _meshes:
        return _meshes[name].mesh
    meshes = _nodes(obj)
    if not meshes:
        return None
    shape = ops_section.shape_of(obj)
    own = getattr(obj, "Placement", None)
    if shape is None or own is None:
        return None
    world = geometry.global_placement(obj)
    rotation, translation = _matrix(world.multiply(own.inverse()))
    above = np.eye(4)
    above[:3, :3] = rotation
    above[:3, 3] = translation
    totals = [above @ below for _coords, _faceset, below in meshes]
    signature = tuple((int(coords.getNodeId()), int(faceset.getNodeId()),
                       tuple(round(float(v), 12) for v in total.ravel()))
                      for (coords, faceset, _below), total in zip(meshes, totals))
    identity = ops_section.Identity(shape, world)
    cached = _meshes.get(name)
    if cached is not None and cached.signature == signature and cached.identity.same(identity):
        _trusted.add(name)
        return cached.mesh
    found = _read_meshes(meshes, totals, shape, world)
    _meshes[name] = _Entry(signature, identity, found, _document_of(obj))
    _trusted.add(name)
    while len(_meshes) > CACHE_MAX:
        oldest = next(iter(_meshes))
        _meshes.pop(oldest)
        _trusted.discard(oldest)
    return found


def drawn_mesh(obj, shape):
    import numpy as np
    from hybriddesign.ops import geometry
    meshes = _nodes(obj)
    own = getattr(obj, "Placement", None)
    if not meshes or own is None or shape is None or shape.isNull():
        return None
    world = geometry.global_placement(obj)
    rotation, translation = _matrix(world.multiply(own.inverse()))
    above = np.eye(4)
    above[:3, :3] = rotation
    above[:3, 3] = translation
    return _read_meshes(meshes, [above @ below for _coords, _faceset, below in meshes], shape, shape.Placement)


def _read_meshes(meshes, totals, shape, world):
    import numpy as np
    read = []
    for (coords, faceset, below), total in zip(meshes, totals):
        local = _field_array(coords.point, "float32", 3, _floats)
        index = _field_array(faceset.coordIndex, "int32", 1,
                             lambda value: [int(_text(value).strip() or 0)])
        if not (len(local) and len(index) and not len(index) % 4 and not np.any(index[3::4] != -1)):
            return None
        triangles = index.reshape(-1, 4)[:, :3]
        if triangles.min() < 0 or triangles.max() >= len(local):
            return None
        read.append((local, triangles, total, below, _drawn_faces(faceset)))
    try:
        faces = int(shape.countElement("Face"))
    except Exception:
        faces = None
    candidates = [read]
    drawn = [entry[4] for entry in read]
    if len(read) > 1 and faces is not None and None not in drawn and sum(drawn) != faces:
        surplus = sum(drawn) - faces
        candidates = [read[:i] + read[i + 1:] for i, count in enumerate(drawn) if count == surplus]
    for chosen in candidates:
        found = _chosen_mesh(chosen, shape, world)
        if found is not None:
            return found
    return None


def _chosen_mesh(chosen, shape, world):
    import numpy as np
    if not chosen:
        return None
    drawn = [entry[4] for entry in chosen]
    faces_drawn = None if None in drawn else sum(drawn)
    tolerance = max(_rounding(local, below, total) for local, _t, total, below, _d in chosen)
    placed = [local @ total[:3, :3].T + total[:3, 3] for local, _t, total, _b, _d in chosen]
    if not _matches(np.concatenate(placed) if len(placed) > 1 else placed[0], faces_drawn, shape,
                    _to_world(world, shape), tolerance):
        return None
    points, tris, offset = [], [], 0
    for local, triangles, total, _below, _drawn in chosen:
        local, triangles = section_fast.weld(local, triangles)
        points.append(local @ total[:3, :3].T + total[:3, 3])
        tris.append(triangles + offset)
        offset += len(local)
    if len(points) == 1:
        return points[0], tris[0]
    return np.concatenate(points), np.concatenate(tris)


def _document_of(obj):
    try:
        return obj.Document.Name
    except Exception:
        return None


def _drawn_faces(faceset):
    try:
        parts = faceset.getField("partIndex")
        from pivy import coin
        return int(coin.cast(parts, "SoMFInt32").getNum()) if parts is not None else None
    except Exception:
        return None


def _to_world(world, shape):
    import numpy as np
    rotation, translation = _matrix(world.multiply(shape.Placement.inverse()))
    matrix = np.eye(4)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = translation
    return matrix


def _rounding(local, below, total):
    import numpy as np
    scale = (float(np.abs(local).max()) + float(np.abs(below[:3, 3]).max())
             + float(np.abs(total[:3, 3]).max()))
    return VERTEX_ROUNDINGS * FLOAT32_UNIT * scale + 1e-9


def _matches(placed, faces_drawn, shape, to_world, tolerance):
    import numpy as np
    try:
        faces = int(shape.countElement("Face"))
    except Exception:
        try:
            faces = len(shape.Faces)
        except Exception:
            return False
    if faces_drawn is not None and faces_drawn != faces:
        return False
    if placed is None or not len(placed):
        return False
    from hybriddesign.ops import geometry
    try:
        points = np.array([(v.Point.x, v.Point.y, v.Point.z) for v in geometry.unnamed(shape).Vertexes],
                          dtype=np.float64).reshape(-1, 3)
    except Exception:
        return False
    if not len(points):
        return False
    vertices = points @ to_world[:3, :3].T + to_world[:3, 3]
    return _all_on_points(vertices, np.asarray(placed, dtype=np.float64), float(tolerance))


def _all_on_points(vertices, points, tolerance):
    import numpy as np

    if not np.isfinite(vertices).all() or not (tolerance > 0):
        return False
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) == 0:
        return len(vertices) == 0
    cube = 2.0 * tolerance
    primes = np.array(HASH_PRIMES, dtype=np.int64)
    names = np.floor(points / cube).astype(np.int64) @ primes
    order = np.argsort(names, kind="stable")
    names = names[order]
    steps = np.array([(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)],
                     dtype=np.int64)
    cells = np.floor(vertices / cube).astype(np.int64)
    asked = ((cells[:, None, :] + steps[None, :, :]) @ primes).ravel()
    first = np.searchsorted(names, asked, "left")
    counts = np.searchsorted(names, asked, "right") - first
    total = int(counts.sum())
    if not total:
        return False
    owner = np.repeat(np.arange(len(asked)) // len(steps), counts)
    offset = np.arange(total) - np.repeat(np.cumsum(counts) - counts, counts)
    candidates = order[np.repeat(first, counts) + offset]
    close = np.all(np.abs(points[candidates] - vertices[owner]) <= tolerance, axis=1)
    found = np.zeros(len(vertices), dtype=bool)
    found[owner[close]] = True
    return bool(found.all())


def cap(name, obj, base, normal, span, trust=False):
    started = time.perf_counter()
    try:
        mesh = world_mesh(name, obj, trust)
        if mesh is None:
            return None
        nudge = ops_section.nudge_vector(normal, span)
        made = section_fast.cut(mesh[0], mesh[1], base, normal, nudge, welded=True)
    except Exception as exc:
        App.Console.PrintLog("[HD] section: no fast cap for %s (%s)\n" % (name, exc))
        return None
    if made is None:
        return None
    made["stage"] = "display"
    made["ms"] = round((time.perf_counter() - started) * 1000.0, 2)
    return made
