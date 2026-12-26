# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The standards a sheet is made by."""
import importlib
from contextlib import contextmanager
from contextvars import ContextVar


STANDARDS = (("eskd", "ESKD"), ("iso", "ISO"))
DEFAULT = STANDARDS[0][0]

_made = {}


def get(key):
    if key not in dict(STANDARDS):
        key = DEFAULT
    if key not in _made:
        _made[key] = importlib.import_module("hybriddesign.drawdocs.standards." + key).Standard()
    return _made[key]


_now = ContextVar("standard of the sheet", default=None)


def current():
    return _now.get() or get(DEFAULT)


@contextmanager
def active(key):
    token = _now.set(get(key))
    try:
        yield _now.get()
    finally:
        _now.reset(token)


def say(text):
    std = _now.get()
    return text if std is None or std.key == DEFAULT else std.say(text)
