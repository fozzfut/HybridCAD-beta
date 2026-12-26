# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The Extrude panel's GPU Boolean preview (gui/gpu_csg.py): what to draw, taken from the panel's own answers."""
import weakref

import time

import FreeCAD as App

from hybriddesign.gui import gpu_csg
from hybriddesign.ops import csg_preview as geo
from hybriddesign.ops import extrude, placed

OPS = ("cut", "intersect")


def _matrix(placement):
    import numpy as np
    m = App.Placement(placement).toMatrix()
    return np.array([[m.A11, m.A12, m.A13, m.A14], [m.A21, m.A22, m.A23, m.A24],
                     [m.A31, m.A32, m.A33, m.A34], [0.0, 0.0, 0.0, 1.0]], dtype=np.float64)


def _color(body):
    vp, _obj = gpu_csg.drawing_view_provider(body)
    for v in (vp, getattr(body, "ViewObject", None)):
        if v is None:
            continue
        try:
            mats = v.ShapeAppearance
            if mats:
                return tuple(mats[0].DiffuseColor[:3])
        except Exception:
            pass
        try:
            return tuple(v.ShapeColor[:3])
        except Exception:
            pass
    return (0.8, 0.8, 0.8)


TAPER_SIGN = 1.0


def _ident(target):
    occ = getattr(target, "occurrence", None) if placed.is_placed(target) else None
    if occ is not None and occ[0] is not None:
        root, path = occ
        return ("occ", root.Document.Name, root.Name, path or "")
    b = placed.body_of(target)
    return ("body", b.Document.Name, b.Name)


def _offset(body):
    vp, _obj = gpu_csg.drawing_view_provider(body)
    try:
        return str(vp.DisplayMode) == "Flat Lines"
    except Exception:
        return True


def _edge_ink(bodies):
    try:
        from hybriddesign.gui import realistic
        from hybriddesign.ops import pbr
        if realistic.active():
            return tuple(pbr.EDGE_RGB) + (float(pbr.EDGE_ALPHA.get("sharp", 0.42)),)
    except Exception:
        pass
    for b in bodies:
        vp, _obj = gpu_csg.drawing_view_provider(b)
        try:
            return tuple(vp.LineColor[:3]) + (0.9,)
        except Exception:
            pass
    return (0.1, 0.1, 0.1, 0.9)


def _shown(target, single_file):
    if placed.is_placed(target) or not single_file:
        return True
    try:
        return bool(target.ViewObject.isVisible())
    except Exception:
        return True


_previews = weakref.WeakSet()
_listening = [False]


def _alive(obj):
    try:
        return obj is not None and obj.Document is not None and bool(obj.Name)
    except (ReferenceError, RuntimeError, AttributeError):
        return False


def remember(gpu, bodies, rows):
    try:
        gpu.hd_bodies = dict(bodies)
        gpu.hd_targets = {}
        for _name, t in rows.items():
            b = placed.body_of(t)
            gpu.hd_targets[id(t)] = (t, (b.Document.Name, b.Name))
        _previews.add(gpu)
    except Exception as exc:
        App.Console.PrintLog("[HD] the preview's parts are not remembered by name: %s\n" % exc)
    if not _listening[0]:
        try:
            from hybriddesign.gui import linked
            if follow_reload not in linked.RELOAD_LISTENERS:
                linked.RELOAD_LISTENERS.append(follow_reload)
            _listening[0] = True
        except Exception as exc:
            App.Console.PrintLog("[HD] the preview does not follow a file loaded fully: %s\n" % exc)


def target_key_of(gpu, target):
    b = placed.body_of(target)
    if _alive(b):
        return (b.Document.Name, b.Name)
    held = (getattr(gpu, "hd_targets", None) or {}).get(id(target))
    if held is not None and held[0] is target:
        return held[1]
    return None


def follow_reload_preview(gpu, doc_name):
    if gpu is None or not getattr(gpu, "active", False) or getattr(gpu, "scene", None) is None:
        return 0
    bodies = getattr(gpu, "hd_bodies", None) or {}
    try:
        doc = App.getDocument(doc_name) if doc_name in App.listDocuments() else None
    except Exception:
        doc = None
    n = 0
    for key, body in list(bodies.items()):
        if key[0] != doc_name or _alive(body):
            continue
        nb = doc.getObject(key[1]) if doc is not None else None
        if nb is None:
            App.Console.PrintLog("[HD] the preview lost %s#%s: not in the file loaded fully\n" % key)
            continue
        try:
            _mesh, parts = gpu_csg.body_mesh(nb)
            matrices = []
            for inst in gpu.scene.instances:
                if tuple(inst.mesh.key) == tuple(key) and not any((inst.matrix == m).all() for m in matrices):
                    matrices.append(inst.matrix)
            for i, m in enumerate(matrices):
                n += gpu.rebind(key, m, key, (parts or []) if i == 0 else [], replace=(i == 0))
            bodies[key] = nb
        except Exception as exc:
            App.Console.PrintLog("[HD] the preview did not follow %s#%s loaded fully: %s\n" % (key[0], key[1], exc))
    if n:
        App.Console.PrintLog("[HD] the preview follows %s loaded fully (%d places)\n" % (doc_name, n))
    return n


def follow_reload(doc_name):
    return sum(follow_reload_preview(gpu, doc_name) for gpu in list(_previews))


class GpuCut(object):
    def gpu_init(self):
        self.gpu = gpu_csg.Preview()
        self.gpu.on_fallback = self._gpu_fell_back
        self.gpu.on_change = self._gpu_fell_back

        self.ghost.on_clear = self.gpu.clear
        self._gpu_tool = None
        self._gpu_note = ""
        self._gpu_unresolved = False

        self._gpu_mdi = None

        try:
            from hybriddesign.gui import view_lod
            view_lod.LISTENERS.append(self._gpu_mesh_installed)
        except Exception:
            pass
        try:
            import FreeCADGui as Gui
            from PySide import QtWidgets
            mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
            if mdi is not None:
                mdi.subWindowActivated.connect(self._gpu_view_changed)
                self._gpu_mdi = mdi
        except Exception:
            self._gpu_mdi = None

    def _gpu_mesh_installed(self, key):
        if not getattr(self, "gpu", None) or not self.gpu.active or self.gpu.scene is None:
            return
        for inst in self.gpu.scene.instances:
            if inst.target and inst.mesh is not None and tuple(inst.mesh.key) == tuple(key):
                self.schedule_preview()
                return

        try:
            for inst in self.gpu.scene.instances:
                doc = App.getDocument(inst.mesh.key[0])
                body = doc.getObject(inst.mesh.key[1]) if doc is not None else None
                _vp, obj = gpu_csg.drawing_view_provider(body) if body is not None else (None, None)
                if obj is not None and (obj.Document.Name, obj.Name) == tuple(key):
                    self.schedule_preview()
                    return
        except Exception:
            pass

    def _gpu_view_changed(self, *_args):
        if not self._finished and getattr(self, "gpu", None) is not None and (self.gpu.active or self.gpu.view):
            self.schedule_preview()

    def _gpu_fell_back(self):
        if not self._finished:
            self.schedule_preview()

    def gpu_wanted(self, op):
        from hybriddesign.gui import see_through
        return (op in OPS and getattr(self, "gpu", None) is not None and self.gpu.usable()
                and not see_through.wanted(op))

    def gpu_targets(self, result):
        crossed = self.crossed_rows(result)
        rows = dict(getattr(self, "_cut_targets", {}) or {})
        unticked = set()
        from PySide import QtCore
        for i in range(self.cut_list.count()):
            item = self.cut_list.item(i)
            if item.flags() & QtCore.Qt.ItemIsEnabled and item.checkState() != QtCore.Qt.Checked:
                unticked.add(item.data(QtCore.Qt.UserRole))
        single = (getattr(self, "view_doc", None) or self.doc) is self.doc
        cut = [(name, t) for name, t in rows.items() if name in crossed and name not in unticked and _shown(t, single)]
        return cut, rows

    def gpu_show(self, op, result):
        if not self.gpu_wanted(op):
            self.gpu_clear()
            return False
        style = gpu_csg.view_draw_style()
        if style and style not in gpu_csg.STYLES_DRAWN:
            self.gpu_clear()
            return False
        frame = result.get("frame")
        if frame is None:
            self.gpu_clear()
            return False
        try:
            cut, rows = self.gpu_targets(result)
            if not cut:
                self.gpu_clear()
                return False
            bodies = {}
            for name, t in cut:
                b = placed.body_of(t)
                bodies.setdefault((b.Document.Name, b.Name), b)
            if any(gpu_csg.display_mode(b) not in gpu_csg.MODES_DRAWN for b in bodies.values()):
                self.gpu_clear()
                return False
            meshes, hide, uncut, mats = {}, {}, [], {}
            for key, b in bodies.items():
                mesh, parts = gpu_csg.body_mesh(b)
                if mesh is None:
                    uncut.append(b.Label)
                    continue
                if not mesh.closed:
                    uncut.append(b.Label)
                meshes[key] = mesh
                mats[key] = gpu_csg.material(b)
                hide.setdefault(tuple(mesh.key), []).extend(parts)
            if not meshes:
                self.gpu_clear()
                return False

            remember(self.gpu, bodies, rows)
            instances = []
            cut_names = set(name for name, _t in cut)
            for name, t in rows.items():
                b = placed.body_of(t)
                mesh = meshes.get((b.Document.Name, b.Name))
                if mesh is None or not _shown(t, (getattr(self, "view_doc", None) or self.doc) is self.doc):
                    continue
                matrix = _matrix(t.frame) if placed.is_placed(t) else _matrix(App.Placement())
                instances.append(gpu_csg.Instance(mesh, matrix, name in cut_names, _color(b), _offset(b),
                                                  mats.get((b.Document.Name, b.Name)), _ident(t)))

            view = self.ghost.target_view()
            params = [q for q in (gpu_csg.display_params(b, view) for b in bodies.values()) if q]
            chord = min(q[0] for q in params) if params else 0.05
            angle = min(q[1] for q in params) if params else 28.5
            tool = self._gpu_tool_for(frame, chord, angle)
            if tool is None or not tool.ok:
                self.gpu_clear()
                return False
            corners, diag = self._gpu_extent(instances)
            eps = max(diag, 1.0) * geo.EPS_REL
            tool.ahead, tool.behind = self._gpu_reach(frame, corners, diag)
            tool.tan, tool.tan2 = self._gpu_taper()
            tool.eps = eps
            self._gpu_build_walls(tool)
            if not self.gpu.set(instances, tool, op, eps, hide, frame=self._gpu_frame(view), view=view):
                self.gpu_clear()
                return False
            if self.gpu.scene is not None:
                self.gpu.scene.edge_rgba = _edge_ink(bodies.values())
            note = ""
            if self.gpu.unresolved:
                note = ("Preview: more surfaces lie behind each other here than are drawn at once; "
                        "the red tool shape shows the rest of the cut")
            if uncut:
                note = ("Preview: %s shown uncut - %s display mesh is not closed; OK cuts %s exactly"
                        % (", ".join(sorted(set(uncut))[:3]) + (" ..." if len(set(uncut)) > 3 else ""),
                           "its" if len(set(uncut)) == 1 else "their", "it" if len(set(uncut)) == 1 else "them"))
            self._gpu_say(note)
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] GPU preview not built: %s\n" % exc)
            self.gpu_clear()
            return False

    def _gpu_taper(self):
        import math
        try:
            angle = float(self.taper.hd_value())
        except Exception:
            angle = 0.0
        if abs(angle) < 1e-9:
            return 0.0, 0.0
        t = TAPER_SIGN * math.tan(math.radians(angle))
        direction = self._direction()
        return t, (t if direction == "symmetric" else 0.0)

    def _gpu_frame(self, view=None):
        try:
            from hybriddesign.gui import preview
            view = view if view is not None else preview._view()
            m = self.view_frame(view) if view is not None else None
            return None if m is None else _matrix(App.Placement(m))
        except Exception:
            return None

    def _gpu_say(self, note):
        if note == self._gpu_note:
            return
        self._gpu_note = note
        from hybriddesign.gui import status
        if note:
            status.show(note, 8000)

    def _gpu_tool_for(self, frame, chord, angle=28.5):
        forward = frame[1]
        obj, subs = extrude._profile_parts(self._profile_arg())
        key = (picked_key(self), tuple(round(float(v), 12) for v in forward), getattr(self._source, "_revision", None),
               round(chord, 9), round(angle, 6))
        if self._gpu_tool is not None and self._gpu_tool[0] == key:
            return self._gpu_tool[1]
        face = extrude.profile_face(obj, subs)
        tool = gpu_csg.tool_from_face(face, forward, chord, angle)
        self._gpu_tool = (key, tool, face)
        return tool

    def _gpu_extent(self, instances):
        import numpy as np
        pts = []
        for inst in instances:
            if not inst.target or inst.mesh.box is None:
                continue
            lo, hi = inst.mesh.box
            pts.append(geo.transform_corners(geo.box_corners([lo + hi]), inst.matrix))
        if not pts:
            return np.zeros((0, 3)), 1.0
        c = np.concatenate(pts)
        return c, float(np.linalg.norm(c.max(axis=0) - c.min(axis=0)))

    def _gpu_reach(self, frame, corners, diag):
        point, forward, ahead, behind = frame
        far = extrude.PRISM_LENGTH
        ahead = far if ahead is None else float(ahead)
        behind = far if behind is None else float(behind)
        p = (point.x, point.y, point.z)
        f = (forward.x, forward.y, forward.z)
        return geo.clip_span(corners, p, f, ahead, behind, 0.01 * max(diag, 1.0))

    def gpu_follow(self):
        if not getattr(self, "gpu", None) or not self.gpu.active or self.gpu.scene is None:
            return False
        started = time.perf_counter()
        try:
            frame = self._gpu_follow_frame()
            if frame is None:
                return False
            tool = self.gpu.scene.tool
            fwd = (frame[1].x, frame[1].y, frame[1].z)
            if tuple(round(v, 12) for v in fwd) != tuple(round(v, 12) for v in tool.forward):
                return False
            corners, diag = self._gpu_extent(self.gpu.scene.instances)
            ahead, behind = self._gpu_reach(frame, corners, diag)
            tool.tan, tool.tan2 = self._gpu_taper()
            moved = self.gpu.span(ahead, behind, fwd)
            if moved and tool.tapered():
                self._gpu_walls_later()
            handle = getattr(self, "handle", None)
            if moved and handle is not None and getattr(handle, "dragging", False):
                try:
                    from hybriddesign.gui import responsiveness as rs
                    rs.record(self.response_tool(), "follow", (time.perf_counter() - started) * 1000.0)
                except Exception:
                    pass
            return moved
        except Exception as exc:
            App.Console.PrintLog("[HD] GPU preview did not follow: %s\n" % exc)
            return False

    def _gpu_follow_frame(self):
        try:
            if getattr(self, "_extent", None) is not None and self._extent() == "distance":
                from hybriddesign.ops import extrude
                args = dict(self._sweep_args(), bodies=None)
                return extrude.sweep(self._profile_arg(), self.distance.hd_value(), **args)
        except Exception as exc:
            App.Console.PrintLog("[HD] GPU preview: the sweep for the drag was not read (%s)\n" % exc)
        prepared = self._prepared()
        return prepared[1].get("frame") if prepared is not None else None

    WALLS_AFTER_MS = 150

    def _gpu_build_walls(self, tool):
        if not tool.tapered() or self._gpu_tool is None:
            tool.walls = None
            return False
        face = self._gpu_tool[2] if len(self._gpu_tool) > 2 else None
        if face is None:
            return False
        key = tool.span_key()
        if tool.walls is not None and tool.walls[0] == key:
            return True
        try:
            walls = gpu_csg.tapered_walls(face, tool)
        except Exception as exc:
            App.Console.PrintLog("[HD] GPU preview: tapered walls not built, the sweep stays (%s)\n" % exc)
            walls = None
        if walls is None:
            return False
        tool.walls = (key,) + tuple(walls)
        return True

    def _gpu_walls_later(self):
        from PySide import QtCore
        timer = getattr(self, "_gpu_walls_timer", None)
        if timer is None:
            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(self._gpu_walls_now)
            self._gpu_walls_timer = timer
        timer.start(self.WALLS_AFTER_MS)

    def _gpu_walls_now(self):
        if not getattr(self, "gpu", None) or not self.gpu.active or self.gpu.scene is None:
            return
        tool = self.gpu.scene.tool
        if tool is None or not tool.tapered():
            return
        key = tool.span_key()
        holder = gpu_csg.Tool.__new__(gpu_csg.Tool)
        for name in gpu_csg.Tool.__slots__:
            setattr(holder, name, getattr(tool, name))
        if self._gpu_build_walls(holder) and holder.walls is not None:
            self.gpu.walls(holder.walls[1:], key)

    def gpu_clear(self):
        if getattr(self, "gpu", None) is not None:
            self.gpu.clear()
        self._gpu_say("")

    def _gpu_detach(self):
        timer = getattr(self, "_gpu_walls_timer", None)
        if timer is not None:
            timer.stop()
        try:
            from hybriddesign.gui import view_lod
            while self._gpu_mesh_installed in view_lod.LISTENERS:
                view_lod.LISTENERS.remove(self._gpu_mesh_installed)
        except Exception:
            pass
        if self._gpu_mdi is not None:
            try:
                self._gpu_mdi.subWindowActivated.disconnect(self._gpu_view_changed)
            except Exception:
                pass
            self._gpu_mdi = None
        if getattr(self, "gpu", None) is not None:
            self.gpu.on_fallback = None
            self.gpu.on_change = None

    def gpu_end(self):
        if getattr(self, "_gpu_handed", None) is not None:
            return
        self._gpu_detach()
        self.gpu_clear()
        if getattr(self, "gpu", None) is not None:
            self.gpu.release_gl()

    def gpu_rebind(self, pairs):
        gpu = getattr(self, "gpu", None)
        if gpu is None or not gpu.active or gpu.scene is None:
            return 0
        n = 0
        for old, new in pairs or []:
            try:
                old_key = target_key_of(gpu, old)
                nb = placed.body_of(new)
                new_key = (nb.Document.Name, nb.Name)
                if old_key is None:
                    App.Console.PrintLog("[HD] the preview did not follow a copy: the place it drew is not known\n")
                    continue
                if tuple(old_key) == new_key:
                    continue
                mesh, parts = gpu_csg.body_mesh(nb)
                matrix = _matrix(new.frame) if placed.is_placed(new) else _matrix(App.Placement())
                n += gpu.rebind(old_key, matrix, new_key, parts or [])
                bodies = getattr(gpu, "hd_bodies", None)
                if bodies is not None:
                    bodies[new_key] = nb
            except Exception as exc:
                App.Console.PrintLog("[HD] the preview did not follow a copy: %s\n" % exc)
        return n

    def gpu_hand_over(self):
        gpu = getattr(self, "gpu", None)
        if gpu is None or not gpu.active or gpu.scene is None:
            return None
        self._gpu_detach()
        ghost = self.ghost
        last = getattr(self, "_gpu_ghost_args", None)
        if last is not None:
            shape, op, token = last
            try:
                ghost.show(shape, operation=op, key=token, arrow=None, faces=gpu.unresolved, edges=False,
                           overlay=gpu.node())
            except Exception as exc:
                App.Console.PrintLog("[HD] the preview kept its arrow: %s\n" % exc)
        handle = _HandedPreview(gpu, ghost)
        self._gpu_handed = handle
        return handle


class _HandedPreview(object):
    def __init__(self, gpu, ghost):
        self.gpu, self.ghost = gpu, ghost

    def drop(self, keys):
        return self.gpu.drop(keys)

    def keys(self):
        return self.gpu.keys()

    def clear(self):
        try:
            self.gpu.clear()
            self.gpu.release_gl()
        finally:
            self.ghost.clear()


def picked_key(panel):
    from hybriddesign.gui.panels.extrude_panel import picked_inputs
    return picked_inputs(panel.profile)
