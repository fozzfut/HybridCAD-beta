# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Set up the agent's and the voice's environments on this computer (HD_AgentSetup runs this; plain Python 3)."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths

VOICE_PACKAGES = ["av==12.3.0", "ctranslate2==3.24.0", "huggingface_hub<0.26", "tokenizers>=0.13,<0.16",
                  "onnxruntime<1.20", "nvidia-cublas-cu11", "nvidia-cudnn-cu11==8.9.*", "sounddevice", "numpy<2"]
VOICE_NO_DEPS = ["faster-whisper==0.10.1"]
BRIDGE_PACKAGES = ["claude-agent-sdk==0.2.178"]
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def say(step, state, **more):
    more.update(step=step, state=state)
    sys.stdout.write(json.dumps(more, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def run(args):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=FLAGS)
    if p.returncode:
        raise RuntimeError("%s -> %d: %s" % (" ".join(args[:4]), p.returncode,
                                            p.stdout.decode("utf-8", "replace")[-800:]))
    return p.stdout.decode("utf-8", "replace")


def venv(name, versions):
    py = paths.env_python(name, windowless=False)
    if py:
        say(name, "skip", python=py)
        return py
    say(name, "start")
    target = os.path.join(paths.root(), name)
    last = None
    for v in versions:
        try:
            run(["py", "-%s" % v, "-m", "venv", target])
            break
        except Exception as exc:
            last = exc
    else:
        raise RuntimeError("no Python %s for %s (py launcher): %s" % (" / ".join(versions), name, last))
    py = paths.env_python(name, windowless=False)
    run([py, "-m", "pip", "install", "-q", "--upgrade", "pip"])
    say(name, "done", python=py)
    return py


def install(py, step, packages, no_deps=False):
    say(step, "start", packages=packages)
    args = [py, "-m", "pip", "install", "-q", "--only-binary", ":all:"] + (["--no-deps"] if no_deps else []) + packages
    run(args)
    say(step, "done")


def own_environment(name, step, packages):
    say(step, "start", packages=packages)
    target = paths.own_packages(name)
    new = target + ".new"
    shutil.rmtree(new, ignore_errors=True)
    run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--no-cache-dir", "--only-binary", ":all:",
         "--target", new] + packages)
    folder = os.path.dirname(target)
    for old in os.listdir(folder):
        if old.startswith("python-") and old != os.path.basename(new):
            shutil.rmtree(os.path.join(folder, old), ignore_errors=True)
    for wait in (0.5, 1, 2, 4, 8, None):
        try:
            os.replace(new, target)
            break
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)
    say(step, "done")


def voice(model):
    py = venv("voice-env", ["3.9"])
    if run([py, "-m", "pip", "list"]).find("faster-whisper") < 0:
        install(py, "voice packages", VOICE_PACKAGES)
        install(py, "faster-whisper", VOICE_NO_DEPS, no_deps=True)
    else:
        say("voice packages", "skip")
    say("model " + model, "start")
    code = ("import sys; sys.path.insert(0, %r); import voice_service as v; print(v.model_path(%r))" % (HERE, model))
    path = run([py, "-c", code]).strip().splitlines()[-1]
    say("model " + model, "done", path=path)
    out = run([py, "-c", "import sys; sys.path.insert(0, %r); import voice_service as v; v.cuda_dlls(); "
                         "import ctranslate2; print(ctranslate2.get_cuda_device_count())" % HERE]).strip()
    say("GPU", "done", cuda_devices=int(out.splitlines()[-1]))


POPPLER_URL = "https://github.com/oschwartz10612/poppler-windows/releases/download/v24.08.0-0/Release-24.08.0-0.zip"
POPPLER_SHA256 = "58a6f9ae269756231d2f9aa6cba39d75fec6deacaf3c4a50683383b5f3d5a527"


def poppler():
    if paths.poppler_bin():
        say("poppler", "skip", path=paths.poppler_bin())
        return
    import hashlib
    import urllib.request
    import zipfile
    say("poppler", "start", url=POPPLER_URL)
    target = os.path.join(paths.root(), "poppler.zip")
    with urllib.request.urlopen(POPPLER_URL, timeout=300) as r, open(target, "wb") as f:
        shutil.copyfileobj(r, f)
    with open(target, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    if digest != POPPLER_SHA256:
        os.remove(target)
        raise RuntimeError("poppler.zip has sha256 %s, not the one checked (%s)" % (digest, POPPLER_SHA256))
    with zipfile.ZipFile(target) as z:
        z.extractall(paths.root())
    os.remove(target)
    os.replace(os.path.join(paths.root(), "poppler-24.08.0"), os.path.join(paths.root(), "poppler"))
    say("poppler", "done", path=paths.poppler_bin())


def bridge():
    if paths.package("bridge-env", "claude_agent_sdk"):
        say("bridge packages", "skip")
    elif paths.freecad_home():
        own_environment("bridge-env", "bridge packages", BRIDGE_PACKAGES)
    else:
        install(venv("bridge-env", ["3.14", "3.13", "3.12", "3.11", "3.10"]), "bridge packages", BRIDGE_PACKAGES)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=("voice", "bridge", "poppler"), action="append", default=None)
    ap.add_argument("--model", default="large-v3-turbo")
    a = ap.parse_args()
    os.makedirs(paths.root(), exist_ok=True)
    code = 0
    for name, fn in (("bridge", bridge), ("poppler", poppler), ("voice", lambda: voice(a.model))):
        if a.only and name not in a.only:
            continue
        try:
            fn()
        except Exception as exc:
            say(name, "fail", reason=str(exc))
            code = 1
    say("all", "done" if code == 0 else "fail")
    return code


if __name__ == "__main__":
    sys.exit(main())
