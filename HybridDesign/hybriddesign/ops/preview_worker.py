# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Pure shape work for the private Pull preview process."""
import json
import hashlib
import os
from pathlib import Path
import time
import traceback
from collections import OrderedDict
from hybriddesign.ops.preview_ipc import write_json as _write_json, read_json as _read_json

_INPUTS = OrderedDict()
_INPUT_BYTES = 32 * 1024 * 1024


def _read_input(path):
    import Part
    data = path.read_bytes()
    if data in _INPUTS:
        shape = _INPUTS.pop(data)
        _INPUTS[data] = shape
        return shape
    shape = Part.Shape()
    shape.read(str(path))
    if len(data) <= _INPUT_BYTES:
        while _INPUTS and (len(_INPUTS) >= 8 or sum(map(len, _INPUTS)) + len(data) > _INPUT_BYTES):
            _INPUTS.popitem(last=False)
        _INPUTS[data] = shape
    return shape


class Cancelled(Exception):
    pass


def _go_on(folder):
    if (folder / 'cancelled').exists():
        raise Cancelled()


def job_kind(request):
    return request.get('kind') or 'pull'


def build_job(folder):
    request = _read_json(folder / 'input.json')
    if job_kind(request) == 'fillet':
        return build_fillet_job(folder, request)
    return _build_pull_job(folder, request)


def _mesh_pieces(folder, parts, deviation):
    from hybriddesign.ops import meshing
    pieces = []
    for operation, shape in parts:
        if shape is None or shape.isNull():
            continue
        shape.exportBrep(str(folder / (operation + '.brep')))
        points, triangles = meshing.triangulate(shape, deviation)
        lines = [[[p.x, p.y, p.z] for p in line]
                 for line in (meshing.polyline(edge, deviation) for edge in shape.Edges) if len(line) > 1]
        pieces.append({'operation': operation, 'points': [[p.x, p.y, p.z] for p in points],
                       'triangles': triangles, 'lines': lines})
    return pieces


def build_fillet_job(folder, request):
    from hybriddesign.ops import fillet_feature, fillet_ghost
    shape = _read_input(folder / 'source.brep')
    edges = [(int(index), float(radius)) for index, radius in request['edges']]
    through = bool(request.get('through', False))
    chamfer = bool(request.get('chamfer', False))
    start = time.perf_counter()
    after, why = fillet_feature.try_build(shape, edges, through=through and not chamfer, chamfer=chamfer)
    built_s = time.perf_counter() - start
    _go_on(folder)
    rounded = {}
    if through:
        from hybriddesign.ops import fillet_through
        rounded = fillet_through.outcome()
    if after is None:
        return {'ok': True, 'kind': 'fillet', 'built': False, 'why': why, 'pieces': [],
                'timings': {'build_s': built_s, 'ghost_s': 0.0, 'mesh_s': 0.0, 'through': rounded}}
    start = time.perf_counter()

    join, cut = fillet_ghost.differences(after, shape, edges)
    ghost_s = time.perf_counter() - start
    _go_on(folder)
    start = time.perf_counter()
    pieces = _mesh_pieces(folder, (('join', join), ('cut', cut)), request['deviation'])
    return {'ok': True, 'kind': 'fillet', 'built': True, 'why': '', 'pieces': pieces,
            'timings': {'build_s': built_s, 'ghost_s': ghost_s, 'mesh_s': time.perf_counter() - start,
                        'through': rounded,
                        'ghost_method': fillet_ghost.LAST.get('method'),
                        'ghost_why': fillet_ghost.LAST.get('why', ''),
                        'ghost_phases': dict(fillet_ghost.LAST.get('phases', {}))}}


def _build_pull_job(folder, request):
    import Part
    from hybriddesign.ops import offset_face, press_pull

    def read(name):
        if name in ('source', 'before'):
            return _read_input(folder / (name + '.brep'))
        shape = Part.Shape()
        shape.read(str(folder / (name + '.brep')))
        return shape

    source = read('source')
    before = source if request['same_before'] else read('before')
    offsets = {int(i): value for i, value in request['offsets']}
    radii = {int(i): value for i, value in request['radii']}
    changes = {}
    start = time.perf_counter()

    def on_search(refusal):
        _go_on(folder)
        if refusal is not None:
            _write_json(folder / 'partial.json', {'ok': False, 'partial': True, 'message': refusal.message})
    offset_face.on_search = on_search
    try:
        after = (offset_face.offset_or_explain(source, offsets, request['mode'], radii, changes)
                 if offsets or radii else source.copy())
    finally:
        offset_face.on_search = None
    _go_on(folder)
    if not offsets and not radii:
        changes.update(grow=(), shrink=())
    built_s = time.perf_counter() - start
    start = time.perf_counter()
    if request['merge']:
        previous = request.get('previous')
        if previous is not None and 'grow' in changes:
            old = {key: tuple(read(name) for name in previous[key]) for key in ('grow', 'shrink')}
            try:
                join, cut = press_pull._merged_differences(source, old, changes)
            except Exception:
                join, cut = press_pull._differences(after, before)
        else:
            join, cut = press_pull._differences(after, before)
    elif 'grow' in changes:
        try:
            join, cut = press_pull._swept_differences(before, changes)
        except Exception:
            join, cut = press_pull._differences(after, before)
    else:
        join, cut = press_pull._differences(after, before)
    ghost_s = time.perf_counter() - start
    start = time.perf_counter()
    output_path = folder / 'after.brep'
    after.exportBrep(str(output_path))

    transported = Part.Shape()
    transported.read(str(output_path))
    if (transported.isNull() or not transported.isValid() or transported.Volume <= offset_face.TOL
            or not transported.Solids or len(transported.Solids) > len(source.Solids)):
        raise ValueError('The serialized preview result is not a valid solid')
    after_digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
    regions = None
    if 'grow' in changes:
        regions = {}
        for key in ('grow', 'shrink'):
            regions[key] = []
            for index, shape in enumerate(changes[key]):
                name = '%s-%d' % (key, index)
                shape.exportBrep(str(folder / (name + '.brep')))
                regions[key].append(name)
    transport_s = time.perf_counter() - start
    start = time.perf_counter()
    pieces = _mesh_pieces(folder, (('join', join), ('cut', cut)), request['deviation'])
    return {'ok': True, 'regions': regions, 'pieces': pieces, 'after_sha256': after_digest,
            'timings': {'build_s': built_s, 'ghost_s': ghost_s, 'transport_s': transport_s,
                        'mesh_s': time.perf_counter() - start}}


def main(directory):
    from hybriddesign.ops import offset_face
    from hybriddesign.ops import runtime_identity
    root = Path(directory).resolve()
    worker_runtime = runtime_identity.current()
    parent_runtime = json.loads(os.environ['HD_PREVIEW_PARENT_RUNTIME'])
    problem = runtime_identity.mismatch(parent_runtime, worker_runtime)
    _write_json(root / 'ready.json', {'pid': os.getpid(), 'runtime': worker_runtime,
                                    'parent_runtime': parent_runtime, 'error': problem})
    if problem:
        return
    parent = os.environ.get('HD_PREVIEW_PARENT_PID')
    looked = time.monotonic()
    while not (root / 'stop').exists():
        commands=list(root.glob('command-*.json'))
        if not commands:
            time.sleep(0.02)
            if parent and time.monotonic() - looked > 1.0:
                looked = time.monotonic()
                from hybriddesign.ops.section import _process_alive
                if not _process_alive(int(parent)):
                    break
            continue
        if len(commands)!=1:
            raise RuntimeError('Preview protocol has more than one active command')
        command=commands[0]
        request=_read_json(command)
        command.unlink()
        token = request['token']
        folder = (root / token).resolve()
        if folder.parent != root or not folder.is_dir():
            raise RuntimeError('Preview command refers to an invalid job folder')
        try:
            result = build_job(folder)
        except offset_face.OffsetRefused as exc:
            result = {'ok': False, 'refused': True, 'message': exc.message, 'hint': exc.hint}
        except Cancelled:
            result = {'ok': False, 'cancelled': True}
        except Exception:
            result = {'ok': False, 'error': traceback.format_exc()}
        _write_json(folder / 'output.json', result)
    from hybriddesign.leave import end_process
    end_process()
