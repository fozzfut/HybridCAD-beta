# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The voice input of HybridCAD: speech -> text on this machine, with Whisper."""
import argparse
import base64
import gc
import glob
import hmac
import json
import os
import re
import site
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths

RATE = 16000
PARTIAL_S = 1.0
POLL_GONE_S = 6.0
MAX_RECORD_S = 120.0
MODELS = {
    "large-v3": "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "deepdml/faster-whisper-large-v3-turbo-ct2",
    "medium": "Systran/faster-whisper-medium",
    "small": "Systran/faster-whisper-small",
}
DEFAULT_MODEL = "large-v3-turbo"


def models_dir():
    return os.path.join(paths.root(), "models")


def model_path(name):
    if os.path.isdir(name):
        return name
    path = os.path.join(models_dir(), name)
    if not os.path.isfile(os.path.join(path, "model.bin")):
        from huggingface_hub import snapshot_download
        snapshot_download(MODELS.get(name, name), local_dir=path, local_dir_use_symlinks=False)
    return path


def cuda_dlls():
    roots = [p for p in site.getsitepackages() if p.endswith("site-packages")]
    for root in roots:
        for d in glob.glob(os.path.join(root, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except (OSError, AttributeError):
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


class Engine(object):
    def __init__(self, model=DEFAULT_MODEL, device="auto", compute=None):
        self.name = model
        self.device = device
        self.compute = compute
        self.model = None
        self.lock = threading.Lock()

    def load(self):
        with self.lock:
            if self.model is not None:
                return
            cuda_dlls()
            import ctranslate2
            from faster_whisper import WhisperModel
            device = self.device
            if device == "auto":
                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            compute = self.compute or ("int8_float16" if device == "cuda" else "int8")
            self.model = WhisperModel(model_path(self.name), device=device, compute_type=compute)
            self.device, self.compute = device, compute

    def unload(self):
        with self.lock:
            self.model = None
        gc.collect()

    def transcribe(self, pcm, prompt=None, beam=5, language="ru"):
        audio = to_audio(pcm) if isinstance(pcm, (bytes, bytearray)) else pcm
        with self.lock:
            if self.model is None:
                raise RuntimeError("the model is not loaded")

            segments, _info = self.model.transcribe(
                audio, language=language, beam_size=beam, initial_prompt=prompt or None, vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500}, condition_on_previous_text=False,
                without_timestamps=True)
            return clean(" ".join(s.text.strip() for s in segments))


_NOTHING = re.compile(r"продолжение следует|субтитр|редактор субтитров|спасибо за (просмотр|внимание)|"
                      r"подписывайтесь|ставьте лайк|dimatorzok|amara\.org|"
                      r"thank(s| you)( so much| very much)? for watching|subtitles by|(like and|don't forget to) subscribe", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


def clean(text):
    keep = [t for t in _SENTENCE.split((text or "").strip()) if t and not _NOTHING.search(t)]
    return " ".join(keep).strip()


class FakeEngine(Engine):
    LOAD_S = 0.3

    def __init__(self, text):
        Engine.__init__(self, "fake")
        self.text = text
        self.device, self.compute = "none", "none"
        self.full_s = 1.5

    def load(self):
        time.sleep(self.LOAD_S)
        self.model = "fake"

    def transcribe(self, pcm, prompt=None, beam=5, language="ru"):
        if self.model is None:
            raise RuntimeError("the model is not loaded")
        words = self.text.replace("<language>", language).split()
        seconds = len(pcm) / 2.0 / RATE
        n = len(words) if beam > 1 else max(1, min(len(words), int(len(words) * seconds / self.full_s)))
        return " ".join(words[:n])


class FakeRecorder(object):
    def __init__(self):
        self.started = None
        self.stopped = None

    def start(self):
        self.started, self.stopped = time.time(), None

    def stop(self):
        if self.started is not None and self.stopped is None:
            self.stopped = time.time()

    @property
    def recording(self):
        return self.started is not None and self.stopped is None

    def pcm(self):
        if self.started is None:
            return b""
        return b"\0\0" * int(((self.stopped or time.time()) - self.started) * RATE)


class Recorder(object):
    def __init__(self):
        self.stream = None
        self.chunks = []
        self.lock = threading.Lock()

    def start(self):
        import sounddevice as sd
        self.stop()
        with self.lock:
            self.chunks = []

        def take(data, _frames, _time, _status):
            with self.lock:
                self.chunks.append(bytes(data))

        self.stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", callback=take)
        self.stream.start()

    def stop(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            stream.stop()
            stream.close()

    @property
    def recording(self):
        return self.stream is not None

    def pcm(self):
        with self.lock:
            return b"".join(self.chunks)


def to_audio(pcm):
    import numpy as np
    return np.frombuffer(pcm, dtype=np.int16).astype("float32") / 32768.0


class Service(object):
    def __init__(self, engine, idle_unload=300.0, log=None, recorder=None):
        self.engine = engine
        self.recorder = recorder or Recorder()
        self.idle_unload = idle_unload
        self.last_use = time.time()
        self.loading = False
        self.error = None
        self.prompt, self.language = None, "ru"
        self.partial = {"text": "", "seconds": 0.0, "audio_s": 0.0}
        self.partial_done_s = 0.0
        self.last_poll = time.time()
        self.log = log
        self.stop_event = threading.Event()

    def say(self, text):
        if self.log:
            with open(self.log, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%H:%M:%S"), text))

    def ensure_loaded(self):
        if self.engine.model is not None or self.loading:
            return
        self.loading = True

        def run():
            t = time.perf_counter()
            try:
                self.engine.load()

                self.engine.transcribe(b"\0\0" * RATE, beam=1)
                self.error = None
                self.say("model %s loaded on %s/%s in %.1f s" % (self.engine.name, self.engine.device,
                                                                 self.engine.compute, time.perf_counter() - t))
            except Exception as exc:
                self.error = "the model did not load: %s: %s" % (type(exc).__name__, exc)
                self.say(self.error + "\n" + traceback.format_exc())
            finally:
                self.loading = False
        threading.Thread(target=run, name="voice-load", daemon=True).start()

    def wait_loaded(self, timeout=600.0):
        end = time.time() + timeout
        while (self.loading or self.engine.model is None) and time.time() < end:
            if not self.loading and self.engine.model is None:
                self.ensure_loaded()
            if self.error and not self.loading:
                raise RuntimeError(self.error)
            time.sleep(0.05)
        if self.engine.model is None:
            raise RuntimeError(self.error or "the model did not load in %.0f s" % timeout)

    def status(self, _args):
        return {"loaded": self.engine.model is not None, "loading": self.loading, "recording": self.recorder.recording,
                "model": self.engine.name, "device": self.engine.device, "compute": self.engine.compute,
                "error": self.error}

    def listen(self, args):
        self.last_use = time.time()
        self.last_poll = time.time()
        if self.engine.model is not None:
            self.error = None
        self.prompt, self.language = args.get("prompt") or None, args.get("language") or "ru"
        self.partial = {"text": "", "seconds": 0.0, "audio_s": 0.0}
        self.partial_done_s = 0.0
        self.ensure_loaded()
        try:
            self.recorder.start()
        except Exception as exc:
            raise RuntimeError("no microphone: %s" % exc)
        return self.status({})

    def get_partial(self, _args):
        self.last_use = time.time()
        self.last_poll = time.time()
        out = dict(self.partial)
        out["recording"] = self.recorder.recording
        out["loaded"] = self.engine.model is not None
        out["error"] = self.error
        return out

    def stop(self, _args):
        self.last_use = time.time()
        self.recorder.stop()
        pcm = self.recorder.pcm()
        audio_s = len(pcm) / 2.0 / RATE
        if audio_s < 0.2:
            return {"text": "", "seconds": 0.0, "audio_s": round(audio_s, 2)}
        self.wait_loaded()
        t = time.perf_counter()
        text = self.engine.transcribe(pcm, prompt=self.prompt, beam=5, language=self.language)
        dt = time.perf_counter() - t
        self.say("heard %.1f s in %.2f s: %s" % (audio_s, dt, text))
        return {"text": text, "seconds": round(dt, 3), "audio_s": round(audio_s, 2)}

    def cancel(self, _args):
        self.recorder.stop()
        return {"cancelled": True}

    def transcribe(self, args):
        self.last_use = time.time()
        pcm = base64.b64decode(args.get("pcm16", ""))
        self.wait_loaded()
        t = time.perf_counter()
        text = self.engine.transcribe(pcm, prompt=args.get("prompt"), beam=int(args.get("beam", 5)),
                                      language=args.get("language") or "ru")
        return {"text": text, "seconds": round(time.perf_counter() - t, 3)}

    def tick(self):
        if self.recorder.recording and (time.time() - self.last_poll > POLL_GONE_S
                                        or len(self.recorder.pcm()) / 2.0 / RATE > MAX_RECORD_S):
            self.recorder.stop()
            self.say("recording stopped: no poll for %.0f s or longer than %.0f s" % (POLL_GONE_S, MAX_RECORD_S))
        if self.recorder.recording and self.engine.model is not None:
            pcm = self.recorder.pcm()
            audio_s = len(pcm) / 2.0 / RATE
            if audio_s - self.partial_done_s >= 0.5:
                t = time.perf_counter()
                try:
                    text = self.engine.transcribe(pcm, prompt=self.prompt, beam=1, language=self.language)
                    self.partial = {"text": text, "seconds": round(time.perf_counter() - t, 3),
                                    "audio_s": round(audio_s, 2)}
                    self.partial_done_s = audio_s
                except Exception as exc:
                    self.error = "the partial text failed: %s" % exc
        if (self.engine.model is not None and not self.recorder.recording
                and time.time() - self.last_use > self.idle_unload):
            self.engine.unload()
            self.say("model unloaded after %.0f s unused" % self.idle_unload)

    def run_ticks(self):
        while not self.stop_event.wait(PARTIAL_S if self.recorder.recording else 1.0):
            try:
                self.tick()
            except Exception as exc:
                self.say("tick: %s" % exc)


ROUTES = {"/status": "status", "/listen": "listen", "/partial": "get_partial", "/stop": "stop", "/cancel": "cancel",
          "/transcribe": "transcribe"}


def make_handler(service, token, on_quit):
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            host = (self.headers.get("Host") or "").split(":")[0]
            given = self.headers.get("Authorization") or ""
            if host not in ("127.0.0.1", "localhost") or self.headers.get("Origin"):
                return self._send(403, {"error": "only HybridCAD on this machine"})
            if not hmac.compare_digest(given.encode("utf-8"), ("Bearer " + token).encode("utf-8")):
                return self._send(401, {"error": "a token is needed"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                args = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            path = self.path.split("?")[0]
            if path == "/quit":
                self._send(200, {"quit": True})
                threading.Thread(target=on_quit, daemon=True).start()
                return
            name = ROUTES.get(path)
            if name is None:
                return self._send(404, {"error": "no %s" % path})
            try:
                return self._send(200, getattr(service, name)(args))
            except Exception as exc:
                service.say("%s failed: %s" % (path, traceback.format_exc()))
                return self._send(500, {"error": "%s: %s" % (type(exc).__name__, exc)})

    return Handler


def parent_alive(pid):
    if not pid:
        return True
    import ctypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    code = ctypes.c_ulong()
    try:
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259
    finally:
        kernel.CloseHandle(handle)


def main(argv=None):
    from http.server import ThreadingHTTPServer
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--compute", default=None)
    ap.add_argument("--parent", type=int, default=0)
    ap.add_argument("--idle-unload", type=float, default=300.0)
    ap.add_argument("--preload", action="store_true")
    ap.add_argument("--fake-text", default=None, help="tests: no model, no microphone; this text is 'heard'")
    a = ap.parse_args(argv)
    token = os.environ.get("HD_VOICE_TOKEN", "")
    if len(token) < 32:
        sys.stderr.write("HD_VOICE_TOKEN is not set\n")
        return 2
    log = os.path.splitext(a.state)[0] + ".log"
    if a.fake_text is not None:
        service = Service(FakeEngine(a.fake_text), a.idle_unload, log=log, recorder=FakeRecorder())
    else:
        service = Service(Engine(a.model, a.device, a.compute), a.idle_unload, log=log)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service, token, lambda: server.shutdown()))
    server.daemon_threads = True
    threading.Thread(target=service.run_ticks, name="voice-ticks", daemon=True).start()

    def watch_parent():
        while not service.stop_event.wait(2.0):
            if not parent_alive(a.parent):
                service.say("HybridCAD %s is gone: quitting" % a.parent)
                server.shutdown()
                return
    threading.Thread(target=watch_parent, name="voice-parent", daemon=True).start()
    if a.preload:
        service.ensure_loaded()
    tmp = a.state + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"port": server.server_address[1], "pid": os.getpid(), "model": a.model}, f)
    os.replace(tmp, a.state)
    service.say("listening on 127.0.0.1:%d, model %s" % (server.server_address[1], a.model))
    try:
        server.serve_forever()
    finally:
        service.stop_event.set()
        service.recorder.stop()
        try:
            os.remove(a.state)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
