# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The geometry behind the section display mode: which parts the plane crosses, and the cap faces."""
import json
import time
from collections import OrderedDict

NUDGE_FRACTION = 2.0e-4
PLANE_FACTOR = 3.0
DEFAULT_BUDGET_S = 20.0
DEFAULT_PART_BUDGET_S = 8.0


QUICK_LIMIT_FACTOR = 3.0


def corners(box):
    xmin, ymin, zmin, xmax, ymax, zmax = box
    return [(x, y, z) for x in (xmin, xmax) for y in (ymin, ymax) for z in (zmin, zmax)]


def straddles(box, base, normal, tolerance=1e-7):
    distances = [sum((corner[i] - base[i]) * normal[i] for i in range(3)) for corner in corners(box)]
    return min(distances) < -tolerance and max(distances) > tolerance


def crossing(boxes, base, normal, tolerance=1e-7):
    return [name for name, box in boxes.items() if straddles(box, base, normal, tolerance)]


def nudge_vector(normal, span, fraction=NUDGE_FRACTION):
    step = span * fraction
    return tuple(-normal[i] * step for i in range(3))


def is_assembly_container(obj):
    try:
        if obj.isDerivedFrom("Part::Feature"):
            return False
    except Exception:
        return False
    try:
        if obj.isDerivedFrom("App::Part"):
            return True
    except Exception:
        pass
    try:
        return bool(obj.hasExtension("App::GroupExtension"))
    except Exception:
        return False


def has_solid(shape):
    try:
        kind = shape.ShapeType
    except Exception:
        return False
    if kind in ("Solid", "CompSolid"):
        return True
    if kind != "Compound":
        return False
    try:
        return int(shape.countElement("Solid")) > 0
    except Exception:
        return False


def drawn(obj, visible, memo=None):
    if not visible(obj):
        return False
    seen = set()
    chain = []
    parent = _parent_group(obj)
    answer = True
    while parent is not None and parent.Name not in seen:
        if memo is not None and parent.Name in memo:
            answer = memo[parent.Name]
            break
        seen.add(parent.Name)
        chain.append(parent.Name)
        if not visible(parent):
            answer = False
            break
        parent = _parent_group(parent)
    if memo is not None:
        for name in chain:
            memo[name] = answer
    return answer


def _parent_group(obj):
    try:
        return obj.getParentGeoFeatureGroup()
    except Exception:
        return None


def cap_source(obj, visible, memo=None):
    if is_assembly_container(obj) or not drawn(obj, visible, memo):
        return None
    if getattr(_parent_group(obj), "TypeId", "") == "PartDesign::Body":
        return None
    shape = shape_of(obj)
    if shape is None or not has_solid(shape):
        return None
    from hybriddesign.ops import geometry
    return shape, geometry.global_placement(obj)


def cap_candidate(obj, visible):
    source = cap_source(obj, visible)
    if source is None:
        return None
    return world_shape(obj, *source)


def cost_order(names, sizes):
    return sorted(names, key=lambda name: sizes.get(name, 0))


def shape_of(obj):
    from hybriddesign.ops.geometry import unnamed
    shape = getattr(obj, "Shape", None)
    if _has_faces(shape):
        return unnamed(shape)
    getter = getattr(obj, "getLinkedObject", None)
    if callable(getter):
        try:
            linked = getter(True)
        except Exception:
            linked = None
        if linked is not None and linked is not obj:
            linked_shape = getattr(linked, "Shape", None)
            if _has_faces(linked_shape):
                return unnamed(linked_shape)
    return None


def _has_faces(shape):
    try:
        return shape is not None and not shape.isNull() and int(shape.countElement("Face")) > 0
    except Exception:
        return False


def world_shape(obj, shape=None, placement=None):
    shape = shape_of(obj) if shape is None else shape
    if shape is None:
        return None
    if placement is None:
        from hybriddesign.ops import geometry
        placement = geometry.global_placement(obj)
    if placement == shape.Placement:
        return shape

    import FreeCAD as App
    moved = shape.transformed(App.Matrix(), False)
    moved.Placement = placement
    return moved


def placement_matrix(placement, digits=12):
    return tuple(round(float(value), digits) for value in placement.toMatrix().A)


class Identity(object):
    __slots__ = ("shape", "matrix")

    def __init__(self, shape, placement):
        self.shape = shape
        self.matrix = placement_matrix(placement)

    def same(self, other):
        if other is None or other.matrix != self.matrix:
            return False
        try:
            return bool(self.shape.isPartner(other.shape))
        except Exception:
            return False


def cache_key(name, base, normal, digits=6):
    offset = round(sum(base[i] * normal[i] for i in range(3)), digits)
    return (name, tuple(round(float(n), digits) for n in normal), offset)


class PartCache(object):
    def __init__(self, limit):
        self.limit = int(limit)
        self._entries = OrderedDict()

    def __len__(self):
        return len(self._entries)

    def clear(self):
        self._entries.clear()

    def get(self, key, identity):
        entry = self._entries.get(key)
        if entry is None or identity is None or not entry[0].same(identity):
            return None
        self._entries.move_to_end(key)
        return entry[1]

    def put(self, key, identity, payload):
        if identity is None:
            return False
        self._entries[key] = (identity, payload)
        self._entries.move_to_end(key)
        while len(self._entries) > self.limit:
            self._entries.popitem(last=False)
        return True

    def renew(self, name, identity):
        stale = [key for key, (held, _payload) in self._entries.items()
                 if key[0] == name and not held.same(identity)]
        for key in stale:
            del self._entries[key]
        return len(stale)

    def forget(self, names):
        names = set(names)
        gone = [key for key in self._entries if key[0] in names]
        for key in gone:
            del self._entries[key]
        return len(gone)


def cutting_plane(base, normal, span, factor=PLANE_FACTOR):
    import FreeCAD as App
    import Part
    size = max(span * factor, 1e-3)
    plane = Part.makePlane(size, size, App.Vector(-size / 2.0, -size / 2.0, 0.0))
    rotation = App.Rotation(App.Vector(0, 0, 1), App.Vector(*normal))
    plane.Placement = App.Placement(App.Vector(*base), rotation)
    return plane


def cap_of(shape, plane, nudge):
    import Part
    common = shape.common(plane)
    faces = common.Faces
    if not faces:
        return None
    import FreeCAD as App
    capped = Part.Compound(faces)
    capped.translate(App.Vector(*nudge))
    return capped


MESH_DEVIATION = 0.5
MESH_ANGULAR_DEG = 28.5
FOLD_REACH = 4.0


def display_deflection(shape, deviation=MESH_DEVIATION):
    box = shape.BoundBox
    return max((box.XLength + box.YLength + box.ZLength) / 300.0 * deviation, 1e-4)


def closed_mesh_of(solid, deflection, angular_deg=MESH_ANGULAR_DEG):
    import math
    import MeshPart
    mesh = MeshPart.meshFromShape(Shape=solid, LinearDeflection=float(deflection),
                                  AngularDeflection=math.radians(angular_deg), Relative=False)
    points, triangles = mesh.Topology
    return [(p.x, p.y, p.z) for p in points], triangles


def mesh_loops(points, triangles, base, normal):
    bx, by, bz = base
    nx, ny, nz = normal
    d = [(p[0] - bx) * nx + (p[1] - by) * ny + (p[2] - bz) * nz for p in points]
    positive = [x >= 0.0 for x in d]
    neighbours = {}
    for a, b, c in triangles:
        pa, pb, pc = positive[a], positive[b], positive[c]
        if pa == pb == pc:
            continue
        keys = []
        if pa != pb:
            keys.append((a, b) if a < b else (b, a))
        if pb != pc:
            keys.append((b, c) if b < c else (c, b))
        if pc != pa:
            keys.append((c, a) if c < a else (a, c))
        one, two = keys
        neighbours.setdefault(one, []).append(two)
        neighbours.setdefault(two, []).append(one)
    if any(len(v) != 2 for v in neighbours.values()):
        return None
    loops, seen = [], set()
    for start in neighbours:
        if start in seen:
            continue
        loop, previous, current = [start], None, start
        seen.add(start)
        while True:
            a, b = neighbours[current]
            following = b if a == previous else a
            if following == start:
                break
            if following in seen:
                return None
            seen.add(following)
            loop.append(following)
            previous, current = current, following
        loops.append(loop)

    def crossing(key):
        a, b = key
        t = d[a] / (d[a] - d[b])
        pa, pb = points[a], points[b]
        return (pa[0] + (pb[0] - pa[0]) * t, pa[1] + (pb[1] - pa[1]) * t, pa[2] + (pb[2] - pa[2]) * t)

    return [[crossing(key) for key in loop] for loop in loops]


def _crossings(loops, axes, cell):
    ax, ay = axes
    flat = [[(p[ax], p[ay]) for p in loop] for loop in loops]
    grid = {}
    for li, loop in enumerate(flat):
        count = len(loop)
        for i in range(count):
            (x1, y1), (x2, y2) = loop[i], loop[(i + 1) % count]
            for gx in range(int(min(x1, x2) // cell), int(max(x1, x2) // cell) + 1):
                for gy in range(int(min(y1, y2) // cell), int(max(y1, y2) // cell) + 1):
                    grid.setdefault((gx, gy), []).append((li, i))

    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    found = {}
    for members in grid.values():
        for m in range(len(members)):
            for o in range(m + 1, len(members)):
                (la, ia), (lb, ib) = members[m], members[o]
                if la == lb:
                    count = len(flat[la])
                    if (ia - ib) % count in (0, 1, count - 1):
                        continue
                key = (la, ia, lb, ib) if (la, ia) < (lb, ib) else (lb, ib, la, ia)
                if key in found:
                    continue
                la, ia, lb, ib = key
                qa, qb = flat[la], flat[lb]
                p1, p2 = qa[ia], qa[(ia + 1) % len(qa)]
                p3, p4 = qb[ib], qb[(ib + 1) % len(qb)]
                d1, d2 = orient(p3, p4, p1), orient(p3, p4, p2)
                d3, d4 = orient(p1, p2, p3), orient(p1, p2, p4)
                if (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0):
                    t = d1 / (d1 - d2) if d1 != d2 else 0.5
                    found[key] = t
    return [(k[0], k[1], k[2], k[3], t) for k, t in found.items()]


def _untangle(loops, normal, reach):
    k = max(range(3), key=lambda i: abs(normal[i]))
    axes = tuple(i for i in range(3) if i != k)
    loops = [list(loop) for loop in loops]
    cell = max(reach, 1e-9)
    for _round in range(64):
        found = _crossings(loops, axes, cell)
        if not found:
            return loops
        cut = {}
        for la, ia, lb, ib, t in sorted(found):
            if la != lb:
                return None
            loop = loops[la]
            count = len(loop)
            p, q = loop[ia], loop[(ia + 1) % count]
            point = tuple(p[c] + (q[c] - p[c]) * t for c in range(3))
            inner = list(range(ia + 1, ib + 1))
            outer = list(range(ib + 1, count)) + list(range(0, ia + 1))
            removed = inner if len(inner) <= len(outer) else outer
            if any(sum((loop[r][c] - point[c]) ** 2 for c in range(3)) > reach * reach
                   for r in removed):
                return None
            spans = cut.setdefault(la, [])
            if any(not (set(removed).isdisjoint(s[0])) for s in spans):
                continue
            spans.append((set(removed), point, removed is inner, ia, ib))
        for la, spans in cut.items():
            loop = loops[la]
            drop, insert = set(), {}
            for removed, point, is_inner, ia, ib in spans:
                drop |= removed
                insert[ia if is_inner else ib] = point
            fresh = []
            for index, value in enumerate(loop):
                if index in drop:
                    continue
                fresh.append(value)
                if index in insert:
                    fresh.append(insert[index])
            if len(fresh) < 3:
                return None
            loops[la] = fresh
    return None


def _polygon(loop, snap):
    import FreeCAD as App
    import Part
    kept = []
    for point in loop:
        vector = App.Vector(*point)
        if kept and (vector - kept[-1]).Length <= snap:
            continue
        kept.append(vector)
    while len(kept) > 1 and (kept[0] - kept[-1]).Length <= snap:
        kept.pop()
    if len(kept) < 3:
        return None
    return Part.makePolygon(kept + [kept[0]])


def mesh_cap_of(shape, base, normal, nudge, deflection=None):
    import FreeCAD as App
    import Part
    deflection = display_deflection(shape) if deflection is None else deflection
    snap = max(deflection * 1e-6, 1e-9)
    faces = []
    for solid in shape.Solids:
        box = solid.BoundBox
        if not straddles((box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax), base, normal):
            continue
        mesh = closed_mesh_of(solid, deflection)
        loops = mesh_loops(mesh[0], mesh[1], base, normal)
        if not loops:
            continue
        loops = _untangle(loops, normal, FOLD_REACH * deflection)
        if not loops:
            continue
        wires = [w for w in (_polygon(loop, snap) for loop in loops) if w is not None]
        if not wires:
            continue
        try:
            made = Part.makeFace(wires, "Part::FaceMakerBullseye")
        except Exception:
            continue
        made_faces = [f for f in made.Faces if f.Area > snap]
        if made_faces and all(f.isValid() for f in made_faces):
            faces.extend(made_faces)
    if not faces:
        return None
    capped = Part.Compound(faces)
    capped.translate(App.Vector(*nudge))
    return capped


def triangulate(shape, deflection):
    points, triangles = shape.tessellate(max(deflection, 1e-6))
    return [(float(p.x), float(p.y), float(p.z)) for p in points], [tuple(int(i) for i in t) for t in triangles]


def outline_of(shape, deflection):
    lines = []
    for face in shape.Faces:
        for wire in face.Wires:
            try:
                points = wire.discretize(Deflection=max(deflection, 1e-6))
            except Exception:
                try:
                    points = wire.discretize(Number=32)
                except Exception:
                    continue
            if len(points) < 2:
                continue
            polyline = [(float(p.x), float(p.y), float(p.z)) for p in points]
            if polyline[0] != polyline[-1]:
                polyline.append(polyline[0])
            lines.append(polyline)
    return lines


def build_caps(shapes, base, normal, span, budget_s=DEFAULT_BUDGET_S,
               part_budget_s=DEFAULT_PART_BUDGET_S, report=None):
    plane = cutting_plane(base, normal, span)
    nudge = nudge_vector(normal, span)
    deflection = span / 1000.0
    out, skipped = {}, []
    started = time.perf_counter()
    for name, shape in shapes.items():
        if time.perf_counter() - started > budget_s:
            skipped.append(name)
            continue
        part_started = time.perf_counter()
        try:
            capped = cap_of(shape, plane, nudge)
        except Exception as exc:
            skipped.append(name)
            if report is not None:
                report("%s: no cap (%s)" % (name, exc))
            continue
        cost = time.perf_counter() - part_started
        if capped is None:
            continue
        points, triangles = triangulate(capped, deflection)
        out[name] = {"points": points, "triangles": triangles,
                     "outline": outline_of(capped, deflection),
                     "ms": round(cost * 1000.0, 2)}
        if report is not None:
            report("%s: %d faces in %.0f ms" % (name, len(capped.Faces), cost * 1000.0))
        if cost > part_budget_s:
            skipped.extend(n for n in shapes if n not in out and n not in skipped and n != name)
            break
    return {"caps": out, "skipped": skipped,
            "total_ms": round((time.perf_counter() - started) * 1000.0, 1)}


def worker_main(folder, request_name="input.json"):
    import os
    import Part

    folder = str(folder)
    request = json.loads(open(os.path.join(folder, request_name), encoding="utf-8").read())

    shapes_folder = str(request.get("shapes") or folder)
    base = tuple(request["base"])
    normal = tuple(request["normal"])
    span = float(request["span"])
    plane = cutting_plane(base, normal, span)
    nudge = nudge_vector(normal, span)
    deflection = span / 1000.0
    done = []
    for name in request["parts"]:
        _touch(folder, name + ".run")
        started = time.perf_counter()
        failed = False
        try:
            shape = Part.Shape()
            shape.read(os.path.join(shapes_folder, name + ".brep"))
            capped = cap_of(shape, plane, nudge)
        except Exception as exc:
            capped = None
            failed = True
            print("HD-CAP %s failed: %s" % (name, exc), flush=True)
        if capped is not None:
            points, triangles = triangulate(capped, deflection)
            payload = {"name": name, "points": points, "triangles": triangles,
                       "outline": outline_of(capped, deflection),
                       "ms": round((time.perf_counter() - started) * 1000.0, 2)}
            _write(folder, name + ".cap.json", payload)
        else:
            _touch(folder, name + (".fail" if failed else ".none"))
        done.append(name)
        print("HD-CAP %s done in %.0f ms" % (name, (time.perf_counter() - started) * 1000.0),
              flush=True)
    with open(os.path.join(folder, "done.json"), "w", encoding="utf-8") as handle:
        json.dump({"ok": True, "parts": done}, handle)
    print("HD-CAP all done", flush=True)


def quick_main(folder):
    import os
    import Part

    folder = str(folder)
    request = json.loads(open(os.path.join(folder, "input.json"), encoding="utf-8").read())
    shapes_folder = str(request.get("shapes") or folder)
    base = tuple(request["base"])
    normal = tuple(request["normal"])
    span = float(request["span"])
    nudge = nudge_vector(normal, span)
    deflection = span / 1000.0
    for name in request.get("quick_parts") or request["parts"]:
        if os.path.isfile(os.path.join(folder, name + ".cap.json")):
            continue
        started = time.perf_counter()
        shape = Part.Shape()
        shape.read(os.path.join(shapes_folder, name + ".brep"))
        try:
            capped = mesh_cap_of(shape, base, normal, nudge)
        except Exception as exc:
            capped = None
            print("HD-CAP %s quick cap failed: %s" % (name, exc), flush=True)
        if capped is not None:
            points, triangles = triangulate(capped, deflection)
            payload = {"name": name, "points": points, "triangles": triangles,
                       "outline": outline_of(capped, deflection), "stage": "mesh",
                       "ms": round((time.perf_counter() - started) * 1000.0, 2)}
            _write(folder, name + ".quick.json", payload)
        print("HD-CAP %s quick %s in %.0f ms" % (name, "done" if capped is not None else "none",
                                                (time.perf_counter() - started) * 1000.0),
              flush=True)
    print("HD-CAP quick all done", flush=True)


def standby_main(root, parent_pid, idle_s=600.0):
    import os
    import Part
    go = os.path.join(str(root), "go.json")
    started = time.monotonic()
    while True:
        if os.path.isfile(go):
            try:
                job = json.loads(open(go, encoding="utf-8").read())
            except Exception:
                time.sleep(0.005)
                continue
            if job["entry"] == "worker_main":
                worker_main(job["folder"], job.get("request") or "input.json")
            else:
                quick_main(job["folder"])
            return
        if time.monotonic() - started > idle_s or not _process_alive(parent_pid):
            return
        time.sleep(0.01)


def _process_alive(pid):
    import os
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False
    import ctypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x00100000, False, int(pid))
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) == 0x102
    finally:
        kernel.CloseHandle(handle)


def _touch(folder, filename):
    import os
    with open(os.path.join(folder, filename), "w", encoding="utf-8"):
        pass


def _write(folder, filename, payload):
    import os
    temporary = os.path.join(folder, filename + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    os.replace(temporary, os.path.join(folder, filename))
