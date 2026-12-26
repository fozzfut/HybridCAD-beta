# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A display mesh kept on disk, so the second open of a heavy file does not mesh it again."""
import hashlib
import os
import shutil

import FreeCAD as App

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "DisplayMeshCache"
KEY_MB = "DisplayMeshCacheMB"
DEFAULT_MB = 512
VERSION = "2"


def enabled():
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))
    return bool(on)


def limit_mb():
    return max(0, App.ParamGet(PARAM).GetInt(KEY_MB, DEFAULT_MB))


def set_limit_mb(megabytes):
    App.ParamGet(PARAM).SetInt(KEY_MB, int(megabytes))


def directory():
    try:
        root = App.getUserAppDataDir()
    except Exception:
        root = os.path.expanduser("~")
    return os.path.join(root, "HybridDesign", "meshcache")


def freecad_version():
    try:
        return ".".join(App.Version()[:4])
    except Exception:
        return "unknown"


def key(brep_path, deviation, angular):
    digest = hashlib.sha1()
    with open(brep_path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    digest.update(("|%s|%.6f|%.6f|%s" % (VERSION, float(deviation), float(angular),
                                         freecad_version())).encode("utf-8"))
    return digest.hexdigest()


def path_for(name):
    return os.path.join(directory(), name + ".npz")


def get(name):
    if not enabled():
        return None
    path = path_for(name)
    if not os.path.isfile(path):
        return None
    try:
        os.utime(path, None)
    except OSError:
        pass
    return path


def put(name, source):
    if not enabled() or not os.path.isfile(source):
        return None
    try:
        os.makedirs(directory(), exist_ok=True)
        target = path_for(name)
        temporary = target + ".part"
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
        return target
    except Exception as exc:
        App.Console.PrintLog("[HD] display mesh cache: %s was not kept (%s)\n" % (name, exc))
        return None


def size_mb():
    total = 0
    for entry in _entries():
        total += entry[1]
    return round(total / 1e6, 2)


def _entries():
    out = []
    try:
        for name in os.listdir(directory()):
            if not name.endswith(".npz"):
                continue
            path = os.path.join(directory(), name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            out.append((path, stat.st_size, stat.st_atime))
    except OSError:
        pass
    return out


def trim(limit=None):
    limit = limit_mb() if limit is None else limit
    entries = _entries()
    total = sum(e[1] for e in entries)
    cap = limit * 1000000
    if total <= cap:
        return 0
    gone = 0
    for path, size, _atime in sorted(entries, key=lambda e: e[2]):
        if total <= cap:
            break
        try:
            os.remove(path)
            total -= size
            gone += 1
        except OSError:
            pass
    return gone


def clear():
    shutil.rmtree(directory(), ignore_errors=True)
