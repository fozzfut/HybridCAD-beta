# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Where the agent's environments, models and runtime files live, and which Python runs a service (plain Python)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VOICE_SCRIPT = os.path.join(HERE, "voice_service.py")
BRIDGE_SCRIPT = os.path.join(HERE, "bridge.py")


def root():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "HybridCAD-beta", "agent")


def env_python(name, windowless=True):
    scripts = os.path.join(root(), name, "Scripts")
    for exe in (("pythonw.exe", "python.exe") if windowless else ("python.exe",)):
        path = os.path.join(scripts, exe)
        if os.path.isfile(path):
            return path
    return plain_python() if os.path.isdir(own_packages(name)) else None


def own_packages(name):
    return os.path.join(root(), name, "python-%d.%d" % sys.version_info[:2])


def use_packages(name):
    import site
    before = list(sys.path)
    if os.path.isdir(own_packages(name)):
        site.addsitedir(own_packages(name))
        sys.path[:] = [p for p in sys.path if p not in before] + before


def package(name, folder):
    for packages in (os.path.join(root(), name, "Lib", "site-packages"), own_packages(name)):
        if os.path.isdir(os.path.join(packages, folder)):
            return os.path.join(packages, folder)
    return None


def claude_exe():
    sdk = package("bridge-env", "claude_agent_sdk")
    path = os.path.join(sdk, "_bundled", "claude.exe") if sdk else ""
    return path if path and os.path.isfile(path) else None


def missing(part):
    if part == "agent":
        wanted = (("the bridge to Claude Code", env_python("bridge-env", windowless=False) and claude_exe()),
                  ("the PDF reader", poppler_bin()))
    else:
        model = os.path.join(root(), "models", "large-v3-turbo", "model.bin")
        wanted = (("the speech recognition", env_python("voice-env") and package("voice-env", "faster_whisper")),
                  ("its model", os.path.isfile(model)))
    return [name for name, there in wanted if not there]


def plain_python():
    exe = sys.executable or ""
    if os.path.basename(exe).lower().startswith("freecad"):
        cand = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.isfile(cand):
            return cand
    return exe


def freecad_home():
    exe = sys.executable or ""
    if os.path.basename(os.path.dirname(exe)).lower() == "bin":
        home = os.path.dirname(os.path.dirname(exe))
        if os.path.isdir(os.path.join(home, "Mod")) or os.path.isdir(os.path.join(home, "data")):
            return home
    return None


def poppler_bin():
    places = []
    if freecad_home():
        places.append(os.path.join(freecad_home(), "tools", "poppler", "Library", "bin"))
    places.append(os.path.join(root(), "poppler", "Library", "bin"))
    for path in places:
        if os.path.isfile(os.path.join(path, "pdftoppm.exe")):
            return path
    return None
