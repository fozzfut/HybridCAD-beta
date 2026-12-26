# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One private geometry worker, with a single latest pending request and GUI callbacks."""
import atexit
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

import FreeCAD as App
from PySide import QtCore
from hybriddesign.ops.preview_ipc import write_json as _atomic_json, read_json as _read_json

_service = None


IDLE_S = 600.0


DROP_S = 1.5


class RuntimeMismatch(RuntimeError):
    pass


class PreviewProcess:
    def __init__(self):
        self.temporary = None
        self.root = None
        self.process = None
        self.log = None
        self.active = None
        self.pending = None
        self.dropped = None
        self.partial_said = False
        self.callbacks = {}
        self.last_used = time.monotonic()
        self.timer = QtCore.QTimer()
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._poll)
        app = QtCore.QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)
        atexit.register(self.close)

    def _start(self):
        if self.process is not None and self.process.poll() is None:
            return
        if self.process is not None:
            abandoned = list(self.callbacks.items())
            self.callbacks.clear()
            self.close()
            for token, callback in abandoned:
                try:
                    callback(token, None, {'ok': False, 'error': 'The preview worker exited unexpectedly'})
                except Exception as exc:
                    App.Console.PrintLog('[HD] preview fallback failed: %s\n' % exc)
        from hybriddesign.ops import runtime_identity
        parent_runtime = runtime_identity.current()
        executable = Path(parent_runtime['executable']).parent / ('FreeCADCmd.exe' if os.name == 'nt' else 'FreeCADCmd')
        if not executable.is_file():
            raise RuntimeError('FreeCADCmd is not available for background previews')
        self.temporary = tempfile.TemporaryDirectory(prefix='hd-pull-preview-', ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        profile = self.root / 'profile'
        profile.mkdir()
        repository = str(Path(__file__).resolve().parents[2])
        shim = self.root / 'worker.py'
        shim.write_text('import sys\nsys.path.insert(0, %r)\nfrom hybriddesign.ops.preview_worker import main\nmain(%r)\n'
                        % (repository, str(self.root)), encoding='utf-8')
        environment = os.environ.copy()
        environment['FREECAD_USER_HOME'] = str(profile)
        environment['FREECAD_USER_DATA'] = str(profile)
        environment['PATH'] = str(executable.parent) + os.pathsep + environment.get('PATH', '')
        environment['HD_PREVIEW_PARENT_RUNTIME'] = json.dumps(parent_runtime)
        environment['HD_PREVIEW_PARENT_PID'] = str(os.getpid())
        self.log = (self.root / 'worker.log').open('w', encoding='utf-8')
        kwargs = {}
        if os.name == 'nt':
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            kwargs.update(startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.process = subprocess.Popen(
                runtime_identity.own_config_args(executable, shim),
                stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
                cwd=str(self.root), env=environment, **kwargs)
        except Exception:
            self.close()
            raise
        self.last_used = time.monotonic()
        self.timer.start()

    def submit(self, request, shapes, callback):
        self._start()
        token = uuid.uuid4().hex
        folder = self.root / token
        folder.mkdir()
        try:
            for name, shape in shapes.items():
                shape.exportBrep(str(folder / (name + '.brep')))
            _atomic_json(folder / 'input.json', request)
        except Exception:
            self._remove(folder)
            raise
        if self.pending is not None:
            old, self.pending = self.pending, None
            self.callbacks.pop(old, None)
            self._remove(self.root / old)
        self.callbacks[token] = callback
        self.pending = token
        self.last_used = time.monotonic()
        self._dispatch()
        return token

    def cancel(self, token):
        self.callbacks.pop(token, None)
        if token == self.pending:
            self.pending = None
            self._remove(self.root / token)
        elif token is not None and token == self.active and self.root is not None:
            self.dropped = time.monotonic()
            try:
                (self.root / token / 'cancelled').write_text('')
            except OSError as exc:
                App.Console.PrintLog('[HD] the preview worker was not told of a cancelled job: %s\n' % exc)

    def _dispatch(self):
        if self.active is not None or self.pending is None or not (self.root / 'ready.json').exists():
            return
        self.active, self.pending = self.pending, None
        self.started = time.monotonic()
        self.partial_said, self.dropped = False, None
        _atomic_json(self.root / ('command-'+self.active+'.json'), {'token': self.active})

    def _start_again(self):
        token = self.pending
        callback = self.callbacks.get(token)
        aside = Path(tempfile.mkdtemp(prefix='hd-pull-preview-job-'))
        try:
            shutil.move(str(self.root / token), str(aside / token))
            self.close()
            if callback is not None:
                self.callbacks[token] = callback
            self._start()
            shutil.move(str(aside / token), str(self.root / token))
            self.pending = token
        finally:
            shutil.rmtree(aside, ignore_errors=True)
        App.Console.PrintLog('[HD] preview: a new worker, the old one was still in a cancelled job\n')

    def _remove(self, folder):
        if self.root is not None and folder.resolve().parent == self.root.resolve() and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)

    def _poll(self):
        try:
            if self.process is None:
                return
            ready = self.root / 'ready.json'
            if ready.exists():
                handshake = _read_json(ready)
                if handshake.get('error'):
                    raise RuntimeMismatch(handshake['error'])
            if self.process.poll() is not None:
                raise RuntimeError('The preview worker exited unexpectedly')
            if self.active is not None:
                folder = self.root / self.active
                output = folder / 'output.json'
                if output.exists():
                    token = self.active
                    callback = self.callbacks.get(token)

                    data = _read_json(output) if callback is not None else None
                    self.active = None
                    self.callbacks.pop(token, None)
                    try:
                        if callback is not None:
                            callback(token, folder, data)
                    finally:
                        self._remove(folder)
                    self.last_used = time.monotonic()
                elif self.dropped is not None and self.pending is not None and time.monotonic() - self.dropped > DROP_S:
                    self._start_again()
                elif not self.partial_said and (folder / 'partial.json').exists():
                    self.partial_said = True
                    callback = self.callbacks.get(self.active)
                    if callback is not None:
                        callback(self.active, folder, _read_json(folder / 'partial.json'))
                elif time.monotonic() - self.started > 120:
                    raise RuntimeError('The preview worker did not finish')
            elif self.pending is not None and time.monotonic() - self.last_used > 15:
                raise RuntimeError('The preview worker did not start')
            self._dispatch()
            if self.active is None and self.pending is None and time.monotonic() - self.last_used > IDLE_S:
                self.close()
        except Exception as exc:
            callbacks = list(self.callbacks.items())
            self.callbacks.clear()
            self.close()
            for token, callback in callbacks:
                try:
                    callback(token, None, {'ok': False, 'error': str(exc),
                                           'runtime_mismatch': isinstance(exc, RuntimeMismatch)})
                except Exception as nested:
                    App.Console.PrintLog('[HD] preview fallback failed: %s\n' % nested)

    def close(self):
        self.timer.stop()
        self.callbacks.clear()
        self.active = self.pending = None
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            try:
                self.process.wait(timeout=0.2)
            except Exception:
                pass
            self.process = None
        if self.log is not None:
            self.log.close()
            self.log = None
        if self.temporary is not None:
            try:
                self.temporary.cleanup()
            except OSError as exc:
                App.Console.PrintLog('[HD] preview temporary files could not be removed: %s\n' % exc)
            self.temporary = None
            self.root = None


def warm():
    try:
        worker = service()
        worker._start()
        worker.last_used = time.monotonic()
        return True
    except Exception as exc:
        App.Console.PrintLog('[HD] the preview worker was not started ahead: %s\n' % exc)
        return False


class _PickWarmup(object):
    def addSelection(self, doc_name, obj_name, sub_name, pnt=None):
        try:
            element = (sub_name or "").rsplit(".", 1)[-1]
            if not element.startswith(("Face", "Edge")):
                return
            import FreeCADGui as Gui
            if type(Gui.activeWorkbench()).__name__ != "HybridDesignWorkbench":
                return
            process = _service.process if _service is not None else None
            if process is None or process.poll() is not None:
                warm()
            else:
                _service.last_used = time.monotonic()
        except Exception as exc:
            App.Console.PrintLog('[HD] preview worker warm-up: %s\n' % exc)


_warmup = None


def install_pick_warmup():
    global _warmup
    if _warmup is not None:
        return True
    import FreeCADGui as Gui
    _warmup = _PickWarmup()
    Gui.Selection.addObserver(_warmup, 0)
    return True


def uninstall_pick_warmup():
    global _warmup
    if _warmup is None:
        return False
    import FreeCADGui as Gui
    try:
        Gui.Selection.removeObserver(_warmup)
    finally:
        _warmup = None
    return True


def service():
    global _service
    if _service is None:
        _service = PreviewProcess()
    return _service
