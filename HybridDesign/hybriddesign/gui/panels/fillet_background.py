# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The Fillet panel's ghost on the preview worker, when it is too heavy for the GUI thread."""
import time
import weakref

import FreeCAD as App
import Part

from hybriddesign.gui import preview, preview_process

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "BackgroundFillet"


BUDGET_MS = 150.0

MS_PER_FACE = 5.0
MS_PER_FACE_EDGE = 0.35


MS_PER_FREE_FACE = 60.0
PLAIN = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")


THROUGH_FACTOR = 3.1


def estimated_ms(faces, edges):
    return MS_PER_FACE * faces + MS_PER_FACE_EDGE * faces * edges


def free_faces(shape):
    return sum(1 for f in shape.Faces if not f.Surface.TypeId.endswith(PLAIN))


def enabled():
    return App.ParamGet(PARAM).GetBool(KEY, True)


def edges_word(count):
    return "edge" if count == 1 else "edges"


def pending_text(count, chamfer=False):
    return "Computing the %s preview: %d %s…" % ("chamfer" if chamfer else "fillet", count, edges_word(count))


def _response_awaiting(panel):
    try:
        from hybriddesign.gui import responsiveness
        tool = getattr(panel, "_response_tool", None)
        if tool:
            responsiveness.awaiting(tool)
    except Exception:
        pass

class BackgroundFillet(object):
    def __init__(self, panel):
        self.panel = weakref.ref(panel)
        self.token = None
        self.key = None
        self.shape = None
        self.count = 0
        self.started = 0.0
        self.disabled = False

    def wanted(self, shape, edges):
        if self.disabled or not enabled() or not hasattr(preview.Ghost, "seed_mesh"):
            return False

        try:
            faces = int(shape.countElement("Face"))
        except Exception:
            faces = len(shape.Faces)
        cost = estimated_ms(faces, len(edges))
        if cost < BUDGET_MS:
            cost += MS_PER_FREE_FACE * free_faces(shape)
        panel = self.panel()
        if cost < BUDGET_MS and panel is not None and panel.through_on() and panel.holes_in_way(shape, edges):
            cost *= THROUGH_FACTOR
        return cost >= BUDGET_MS

    def pending(self, key=None, shape=None):
        if self.token is None:
            return False
        if key is not None and key != self.key:
            return False
        if shape is not None:
            try:
                return shape.isSame(self.shape)
            except Exception:
                return False
        return True

    def start(self, key, shape, edges):
        self.cancel()
        panel = self.panel()
        request = {"kind": "fillet", "edges": [[int(index), float(radius)] for index, radius in edges],
                   "deviation": preview.DEVIATION,
                   "through": bool(panel is not None and panel.through_on()),
                   "chamfer": bool(getattr(panel, "chamfer", False))}
        try:
            token = preview_process.service().submit(request, {"source": shape}, self._completed)
        except Exception as exc:
            self.disabled = True
            App.Console.PrintLog("[HD] background fillet preview unavailable: %s\n" % exc)
            return False
        self.token, self.key, self.shape, self.count = token, key, shape, len(edges)
        self.started = time.perf_counter()
        _response_awaiting(self.panel())
        return True

    def cancel(self):
        if self.token is not None and preview_process._service is not None:
            try:
                preview_process._service.cancel(self.token)
            except Exception:
                pass
        self.token = self.key = self.shape = None
        self.count = 0

    def _completed(self, token, folder, result):
        if token != self.token:
            return
        key, shape = self.key, self.shape
        elapsed_ms = (time.perf_counter() - self.started) * 1000.0
        self.token = self.key = self.shape = None
        panel = self.panel()
        if panel is None or panel._finished or panel._applying:
            return
        try:
            if not result or not result.get("ok"):
                raise RuntimeError((result or {}).get("error", "the preview worker gave no answer"))
            if result.get("built"):
                parts, keys = [None, None], {}
                for piece in result["pieces"]:
                    operation = piece["operation"]
                    part = Part.Shape()
                    part.read(str(folder / (operation + ".brep")))
                    seed = (token, operation)
                    if not panel.ghost.seed_mesh(seed, part, (piece["points"], piece["triangles"]),
                                                 operation, piece["lines"]):
                        raise RuntimeError("the preview mesh could not be displayed")
                    parts[0 if operation == "join" else 1] = part
                    keys[operation] = seed
                prepared = ((parts[0], parts[1]), "", keys)
            else:
                prepared = (None, result.get("why", ""))
        except Exception as exc:
            self.disabled = True
            App.Console.PrintError("[HD] background fillet preview failed: %s\n" % exc)
            panel._refusal = "Fillet preview failed: %s" % exc
            panel.refresh_status()
            if (result or {}).get("runtime_mismatch"):
                panel.ghost.clear()
                return
            panel.background_failed()
            return
        panel.background_done(key, shape, prepared, elapsed_ms, result.get("timings", {}))
