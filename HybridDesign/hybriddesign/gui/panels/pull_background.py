# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Snapshot-only background previews for expensive, non-mutating Pull operations."""
import time
import weakref
import hashlib

import FreeCAD as App
import Part
from PySide import QtCore

from hybriddesign.gui import preview, preview_process
from hybriddesign.ops import blends, geometry, offset_face, press_pull

BUSY = 'Calculating preview...'
LOOKING = 'looking for how far it can go...'


FACE_WORK = 60


def _spec(panel, check_cost=True):
    if panel._distance_problem():
        return None
    body, names, error = panel.targets()
    delta, mode = panel.distance.hd_value(), panel.mode()
    if error or not names or abs(delta) < panel.ZERO:
        return None
    merge, previous = False, None
    if panel.feature is not None:
        owner = panel.feature.BaseFeature
        source = before = owner.Shape
        offsets, radii = press_pull._edit_inputs(panel.feature, names, delta)
    else:
        planned = panel.planned() if hasattr(panel, 'planned') else None
        _feature, role, _what, problem = planned if planned is not None else press_pull.plan_faces(body, names, delta, mode)
        if problem is not None or role != 'offset':
            return None
        owner = body.Tip
        before = owner.Shape
        plan = press_pull.merge_plan(body, names, delta, mode)
        if plan is not None:
            merge = True
            source = plan.feature.BaseFeature.Shape
            offsets, radii = dict(plan.after), {}
            candidate = offset_face.cached_changes(before)
            if candidate and candidate['source'].isSame(source):
                previous = candidate
        else:
            source = before
            offsets, radii = {offset_face.face_index(name): delta for name in names}, {}
    faces = source.Faces

    expensive = (len(faces) >= 32 or (panel.preview_ms or 0) >= 80
                 or len(offsets) * len(faces) >= FACE_WORK)
    if check_cost and not expensive:
        expensive = any(faces[index - 1].Surface.__class__.__name__ == 'BSplineSurface' for index in offsets)
    if check_cost and not expensive:
        expensive = blends.beside_a_blend(source, offsets)
    if check_cost and not expensive:
        return None
    placement = geometry.global_placement(owner).multiply(App.Placement(owner.Shape.Placement).inverse())
    request = {'offsets': sorted(offsets.items()), 'radii': sorted(radii.items()), 'mode': mode,
               'merge': merge, 'same_before': source.isSame(before), 'deviation': preview.DEVIATION}
    shapes = {'source': source}
    if not request['same_before']:
        shapes['before'] = before
    if previous is not None:
        request['previous'] = {}
        for kind in ('grow', 'shrink'):
            request['previous'][kind] = []
            for index, shape in enumerate(previous[kind]):
                name = 'previous-%s-%d' % (kind, index)
                request['previous'][kind].append(name)
                shapes[name] = shape
    fingerprint = (panel.doc.Name, body.Name, owner.Name, mode, merge,
                   tuple(request['offsets']), tuple(request['radii']), tuple(placement.toMatrix().A))
    return {'request': request, 'shapes': shapes, 'source': source, 'before': before,
            'fingerprint': fingerprint, 'placement': placement, 'body_name': body.Name}


def _response_awaiting(panel):
    try:
        from hybriddesign.gui import responsiveness
        tool = getattr(panel, "_response_tool", None)
        if tool:
            responsiveness.awaiting(tool)
    except Exception:
        pass

class BackgroundPull:
    def __init__(self, panel):
        self.panel = weakref.ref(panel)
        self.token = None
        self.key = None
        self.snapshot = None
        self.disabled = False
        self.accept_key = None
        self.refused = None
        self.generation = 0
        self.last_input = None

    def pending(self, key):
        return self.token is not None and self.key == key

    def waiting_text(self):
        if self.refused:
            return self.refused
        return '%s %s' % (BUSY, self.panel().OK_FOLLOWS) if self.accept_key is not None else BUSY

    def cancel(self):
        self.generation += 1
        if self.token is not None and preview_process._service is not None:
            preview_process._service.cancel(self.token)
        self.token = self.key = self.snapshot = self.accept_key = self.refused = None

    def inputs_changed(self, key):
        if key != self.last_input:
            self.generation += 1
            self.last_input = key
        if self.token is not None and self.key != key:
            self.cancel()

    def start(self):
        panel = self.panel()
        if (self.disabled or panel is None or panel._finished or panel._applying
                or not App.ParamGet('User parameter:BaseApp/Preferences/Mod/HybridDesign').GetBool('BackgroundPull', True)
                or not hasattr(preview.Ghost, 'seed_mesh')):
            return False
        try:
            snapshot = _spec(panel)
        except Exception:
            return False
        if snapshot is None:
            return False
        self.cancel()
        self.key, self.snapshot = panel._key(), snapshot
        self.started = time.perf_counter()
        try:
            self.token = preview_process.service().submit(snapshot['request'], snapshot['shapes'], self._completed)
        except Exception as exc:
            self.cancel()
            self.disabled = True
            App.Console.PrintLog('[HD] background Pull unavailable: %s\n' % exc)
            return False
        _response_awaiting(panel)
        panel.refresh_status()
        return True

    def _current(self, panel, snapshot, key=None):
        key = self.key if key is None else key
        if (panel is None or panel._finished or panel._applying or press_pull.trial_running()
                or not panel.document_alive() or panel._key() != key):
            return False
        current = _spec(panel, check_cost=False)
        return (current is not None and current['fingerprint'] == snapshot['fingerprint']
                and current['source'].isSame(snapshot['source']) and current['before'].isSame(snapshot['before']))

    def _refusal(self, panel, snapshot, message, hint):
        from hybriddesign.gui.panels.press_pull_panel import problem_text
        exc = offset_face.OffsetRefused(message, hint)
        return problem_text(press_pull._refused(exc, panel.doc.getObject(snapshot['body_name'])))

    def _completed(self, token, folder, result):
        if token != self.token:
            return
        panel, snapshot = self.panel(), self.snapshot
        if result.get('partial'):
            if panel is not None and not panel._finished:
                self.refused = self._refusal(panel, snapshot, result['message'], LOOKING)
                panel.ghost.clear()
                panel.refresh_status()
            return

        wanted = self.key if self.accept_key is not None and self.accept_key == self.key else None
        try:
            if not self._current(panel, snapshot):
                self.cancel()
                if panel is not None and not panel._finished:
                    panel._plan = None
                    panel.refresh_status()
                return
            if not result.get('ok'):
                if result.get('refused'):
                    refusal = self._refusal(panel, snapshot, result['message'], result.get('hint', ''))
                    panel.ghost.clear()
                    panel._preview = (self.key, refusal)
                    panel.preview_ms = (time.perf_counter() - self.started) * 1000
                    self.cancel()
                    panel.refresh_status()
                    self._accept_later(wanted, snapshot)
                    return
                raise RuntimeError(result.get('error', 'Background preview failed'))

            def read(name):
                shape = Part.Shape()
                shape.read(str(folder / (name + '.brep')))
                return shape

            if hashlib.sha256((folder / 'after.brep').read_bytes()).hexdigest() != result['after_sha256']:
                raise RuntimeError('The validated preview result changed during transfer')
            after = read('after')
            if after.isNull() or not after.Solids:
                raise RuntimeError('The preview worker returned no solid')
            regions = {kind: tuple(read(name) for name in names)
                       for kind, names in (result.get('regions') or {}).items()}
            parts = []
            for piece in result['pieces']:
                operation = piece['operation']
                shape = read(operation)
                key = (token, operation)
                if not panel.ghost.seed_mesh(key, shape, (piece['points'], piece['triangles']), operation, piece['lines']):
                    raise RuntimeError('The preview mesh could not be displayed')
                parts.append((key, shape, [snapshot['placement']], operation))
            if not self._current(panel, snapshot):
                self.cancel()
                return

            request = snapshot['request']
            if request['offsets'] or request['radii']:
                offsets, radii = dict(request['offsets']), dict(request['radii'])
                key = (tuple(sorted((i, round(d, 12)) for i, d in offsets.items() if abs(d) > offset_face.TOL and i not in radii)),
                       request['mode'], tuple(sorted((i, round(r, 12)) for i, r in radii.items() if r > 0)))
                offset_face._BUILT.append((snapshot['source'], key, after, regions))
                del offset_face._BUILT[:-offset_face.BUILT_KEEP]
            if parts:
                panel.ghost.show_instances(parts)
            else:
                panel.ghost.clear()
            panel._preview = (self.key, None)
            panel.preview_ms = (time.perf_counter() - self.started) * 1000
            panel.background_timings = result.get('timings', {})
            if hasattr(panel, '_schedule_thin'):
                panel._built = (self.key, snapshot['source'], after, dict(request['offsets']))
                panel._schedule_thin(self.key)
            completed_key = self.key
            accept = self.accept_key == completed_key
            self.cancel()
            panel.refresh_status()
            if accept:
                generation = self.generation
                def accept_completed():
                    current = self.panel()
                    if self.generation == generation and self._current(current, snapshot, completed_key):
                        current.accept()
                QtCore.QTimer.singleShot(0, accept_completed)
        except Exception as exc:
            self.cancel()
            self.disabled = True
            App.Console.PrintLog('[HD] background Pull failed; using the local preview: %s\n' % exc)
            if panel is not None and not panel._finished and panel.document_alive():
                panel.update_preview()
                self._accept_later(wanted, snapshot)

    def _accept_later(self, key, snapshot):
        if key is None or snapshot is None:
            return
        generation = self.generation

        def accept_waiting():
            current = self.panel()
            try:
                if (self.generation != generation or current is None or current._finished or current._applying
                        or not self._current(current, snapshot, key)):
                    return
            except Exception as exc:
                App.Console.PrintLog('[HD] the Return that waited for the Pull preview was dropped: %s\n' % exc)
                return
            current.accept()
        QtCore.QTimer.singleShot(0, accept_waiting)
