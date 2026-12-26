# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Small JSON files two processes of HybridCAD talk through: the agent's own FreeCAD, the compute pool, the mesh worker."""
import json
import os
import time


HELD_S = 5.0
PAUSE_S = 0.01


def patiently(action, errors=Exception, held=HELD_S):
    end = time.monotonic() + held
    while True:
        try:
            return action()
        except errors:
            if time.monotonic() > end:
                raise
        time.sleep(PAUSE_S)


def write_json(path, value, held=HELD_S, **how):
    path = str(path)
    beside = path + ".tmp"
    text = json.dumps(value, **how)

    def write():
        with open(beside, "w", encoding="utf-8") as f:
            f.write(text)
    patiently(write, PermissionError, held)
    patiently(lambda: os.replace(beside, path), PermissionError, held)


def read_json(path, held=HELD_S):
    def read():
        with open(str(path), encoding="utf-8") as f:
            return json.load(f)
    return patiently(read, (PermissionError, ValueError), held)


def remove(path, held=HELD_S):
    try:
        patiently(lambda: os.remove(str(path)), PermissionError, held)
    except FileNotFoundError:
        pass
