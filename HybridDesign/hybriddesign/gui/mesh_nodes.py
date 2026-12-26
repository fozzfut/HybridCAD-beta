# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The five Coin nodes a Part view provider draws its display mesh from, read and written."""
import FreeCAD as App

KEYS = ("v", "n", "i", "p", "e", "s")


def _coin():
    from pivy import coin
    return coin


NODE_TYPES = ("SoCoordinate3", "SoNormal", "SoBrepFaceSet", "SoBrepEdgeSet", "SoBrepPointSet")
_KINDS = {}


def _own(root):
    coin = _coin()
    from pivy import _coin as raw_coin
    cast, get = coin.cast, raw_coin.SbPList_get
    wanted = [coin.SoType.fromName(name) for name in NODE_TYPES]
    other_root = coin.SoType.fromName("SoFCSelectionRoot")
    group_type = coin.SoGroup.getClassTypeId()
    found = [None] * len(NODE_TYPES)

    stack = [(root, None, -1)]
    while stack and any(f is None for f in found):
        node, parent, index = stack.pop()
        if node is None:
            continue
        kind_key = node.getTypeId().getKey()
        what = _KINDS.get(kind_key)
        if what is None:
            what = _KINDS[kind_key] = (
                not other_root.isBad() and node.isOfType(other_root),
                tuple(k for k, kind in enumerate(wanted) if not kind.isBad() and node.isOfType(kind)),
                node.isOfType(group_type))
        other, matches, is_group = what
        if parent is not None and other:
            continue
        for k in matches:
            if found[k] is None:
                found[k] = node if parent is None else parent.getChild(index)
        if is_group:
            group = cast(node, "SoGroup")
            children = group.getChildren()
            count = children.getLength() if children is not None else 0
            stack.extend((cast(get(children, i), "SoNode"), group, i) for i in range(count - 1, -1, -1))
    return tuple(found)


def find_nodes(vp):
    try:
        root = vp.RootNode
    except Exception:
        return (None,) * 5
    return _own(root)


def _vectors(np, coin, field):
    import itertools
    n = field.getNum()
    if not n:
        return np.array([], dtype=np.float32)
    flat = np.fromiter(itertools.chain.from_iterable(map(coin.SbVec3f.getValue, field.getValues())),
                       np.float32, 3 * n)
    return flat.reshape(-1, 3)


def read_arrays(vp):
    import numpy as np
    coin = _coin()
    coords, norm, faceset, lineset, nodeset = find_nodes(vp)
    out = dict((k, None) for k in KEYS)
    if coords is not None:
        out["v"] = _vectors(np, coin, coords.point)
    if norm is not None:
        out["n"] = _vectors(np, coin, norm.vector)
    if faceset is not None:
        out["i"] = np.array(coin.cast(faceset, "SoIndexedFaceSet").coordIndex.getValues(),
                            dtype=np.int32)
        part = faceset.getField("partIndex")
        if part is not None:
            out["p"] = np.array(coin.cast(part, "SoMFInt32").getValues(), dtype=np.int32)
    if lineset is not None:
        out["e"] = np.array(coin.cast(lineset, "SoIndexedLineSet").coordIndex.getValues(),
                            dtype=np.int32)
    if nodeset is not None:
        try:
            out["s"] = np.array([int(nodeset.startIndex.getValue()),
                                 int(nodeset.numPoints.getValue())], dtype=np.int32)
        except Exception:
            out["s"] = None
    return out


def triangle_count(vp):
    coin = _coin()
    faceset = find_nodes(vp)[2]
    if faceset is None:
        return 0
    return int(coin.cast(faceset, "SoIndexedFaceSet").coordIndex.getNum() // 4)


def node_ids(vp):
    coords, _norm, faceset, _lineset, _nodeset = find_nodes(vp)
    return tuple(None if node is None else int(node.getNodeId()) for node in (coords, faceset))


def draws_own(vp):
    try:
        switch = vp.SwitchNode
        default = int(vp.DefaultMode)
    except Exception:
        return True
    if switch is None:
        return True
    coin = _coin()
    children_type = coin.SoType.fromName("SoFCSelectionRoot")
    if children_type.isBad():
        return True
    count = switch.getNumChildren()

    def shows_children(mode):
        return 0 <= mode < count and switch.getChild(mode).isOfType(children_type)

    active = int(switch.whichChild.getValue())
    return not shows_children(default) or (active >= 0 and not shows_children(active))


def apply_arrays(vp, data):
    coin = _coin()
    coords, norm, faceset, lineset, nodeset = find_nodes(vp)
    if coords is None or faceset is None or data.get("v") is None or data.get("i") is None:
        return False
    v = data["v"]
    coords.point.setValues(0, len(v), v)
    coords.point.setNum(len(v))
    if norm is not None and data.get("n") is not None:
        n = data["n"]
        norm.vector.setValues(0, len(n), n)
        norm.vector.setNum(len(n))
    index = coin.cast(faceset, "SoIndexedFaceSet").coordIndex
    i = data["i"]
    index.setValues(0, len(i), i)
    index.setNum(len(i))
    part = faceset.getField("partIndex")
    if part is not None and data.get("p") is not None:
        p = data["p"]
        field = coin.cast(part, "SoMFInt32")
        field.setValues(0, len(p), p)
        field.setNum(len(p))
    if lineset is not None and data.get("e") is not None:
        e = data["e"]
        line = coin.cast(lineset, "SoIndexedLineSet").coordIndex
        line.setValues(0, len(e), e)
        line.setNum(len(e))
    if nodeset is not None and data.get("s") is not None and len(data["s"]) == 2:
        try:
            nodeset.startIndex = int(data["s"][0])
            nodeset.numPoints = int(data["s"][1])
        except Exception as exc:
            App.Console.PrintLog("[HD] progressive: the vertices were not set (%s)\n" % exc)
    return True


class Arrays(object):
    def __init__(self, path):
        import os
        if not os.path.isfile(path):
            raise IOError("the display mesh %s is not there" % path)
        self.path = path
        self._read = {}

    def __getitem__(self, key):
        if key not in self._read:
            import numpy as np
            with np.load(self.path) as z:
                self._read[key] = z[key] if key in z.files else None
                if key == "p" and "c" in z.files:
                    self._closed = bool(z["c"][0])
        return self._read[key]

    _closed = None

    def closed(self):
        if self._closed is None:
            self["p"]
        return self._closed

    def get(self, key, default=None):
        value = self[key] if key in KEYS else None
        return default if value is None else value

    def __contains__(self, key):
        return key in KEYS and self[key] is not None

    def keys(self):
        return KEYS

    def values(self):
        return [self[k] for k in KEYS]

    def items(self):
        return [(k, self[k]) for k in KEYS]


def load(path):
    return Arrays(path)


SLICE = 8192


class Filler(object):
    def __init__(self, vp, data, slice_ms=6.0, slice_size=SLICE):
        self.vp = vp
        self.data = data
        self.slice_ms = float(slice_ms)
        self.slice_size = int(slice_size)
        self.done = False
        self.ok = False
        self.steps = 0
        self.install_ms = None
        self.applied_at = None
        self._plan = None
        self._spare = {}

    MAKERS = ("v", "n", "i", "p", "e")

    def _prepare(self):
        self._plan = [[key, None, None, 0] for key in self.MAKERS]

    def _open(self, entry):
        coin = _coin()
        key = entry[0]
        values = self.data.get(key)
        if values is None:
            return False
        maker = coin.SoMFVec3f if key in ("v", "n") else coin.SoMFInt32
        field = maker()
        field.setNum(len(values))
        self._spare[key] = field
        entry[1], entry[2] = field, values
        return True

    def remaining(self):
        if self._plan is None:
            return None
        return sum(len(values) - cursor for _k, _f, values, cursor in self._plan
                   if values is not None)

    def _copy(self, live, key):
        spare = self._spare.get(key)
        if live is None or spare is None:
            return False
        try:
            live.copyFrom(spare)
            return True
        except Exception:
            values = self.data[key]
            live.setValues(0, len(values), values)
            live.setNum(len(values))
            return True

    def _install(self):
        import time
        coin = _coin()
        coords, norm, faceset, lineset, nodeset = find_nodes(self.vp)
        if coords is None or faceset is None or "v" not in self._spare or "i" not in self._spare:
            return False
        started = time.perf_counter()
        self._copy(coords.point, "v")
        if norm is not None:
            self._copy(norm.vector, "n")
        self._copy(coin.cast(faceset, "SoIndexedFaceSet").coordIndex, "i")
        part = faceset.getField("partIndex")
        if part is not None:
            self._copy(coin.cast(part, "SoMFInt32"), "p")
        if lineset is not None:
            self._copy(coin.cast(lineset, "SoIndexedLineSet").coordIndex, "e")
        if nodeset is not None and self.data.get("s") is not None and len(self.data["s"]) == 2:
            try:
                nodeset.startIndex = int(self.data["s"][0])
                nodeset.numPoints = int(self.data["s"][1])
            except Exception as exc:
                App.Console.PrintLog("[HD] progressive: the vertices were not set (%s)\n" % exc)
        said = getattr(self.data, "closed", None)
        if said is not None:
            try:
                from hybriddesign.gui import one_side
                one_side.found(self.vp, said())
            except Exception as exc:
                App.Console.PrintLog("[HD] the light of a part was left as it is (%s)\n" % exc)
        self.install_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return True

    def step(self):
        import time
        if self.done:
            return True
        self.steps += 1
        if self._plan is None:
            try:
                self._prepare()
            except Exception as exc:
                App.Console.PrintLog("[HD] progressive: a mesh was not prepared (%s)\n" % exc)
                self.done = True
                return True
        started = time.perf_counter()
        while self._plan and time.perf_counter() - started < self.slice_ms / 1000.0:
            entry = self._plan[0]
            if entry[2] is None:
                if not self._open(entry):
                    self._plan.pop(0)
                continue
            _key, field, values, cursor = entry
            end = min(len(values), cursor + self.slice_size)
            field.setValues(cursor, end - cursor, values[cursor:end])
            entry[3] = end
            if end >= len(values):
                self._plan.pop(0)
        if self._plan:
            return False
        try:
            self.ok = self._install()
        except Exception as exc:
            App.Console.PrintLog("[HD] progressive: a mesh was not put in place (%s)\n" % exc)
            self.ok = False
        self.done = True
        self.applied_at = time.perf_counter()
        self._spare = {}
        return True
