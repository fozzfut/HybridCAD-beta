# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a sheet says of itself while it is being made: words for the window, a first sheet to look at, and how long a better one is looked for."""
import contextlib
import math
import time
from contextvars import ContextVar

_listener = ContextVar("who waits for the sheet", default=None)
_until = ContextVar("when the best there is has to do", default=math.inf)


@contextlib.contextmanager
def heard(listener):
    token = _listener.set(listener)
    try:
        yield
    finally:
        _listener.reset(token)


def waited():
    return _listener.get() is not None


def tell(words, answer=None):
    listener = _listener.get()
    if listener is not None:
        listener({"words": words, "answer": answer})


@contextlib.contextmanager
def search(seconds):
    token = _until.set(min(_until.get(), time.monotonic() + seconds))
    try:
        yield
    finally:
        _until.reset(token)


def late():
    return time.monotonic() > _until.get()
