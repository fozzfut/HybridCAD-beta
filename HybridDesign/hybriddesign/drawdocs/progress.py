# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a sheet says of itself while it is being made: words for the window, a first sheet to look at, and how long a better one is looked for."""
import contextlib
import math
import time
from contextvars import ContextVar

_listener = ContextVar("who waits for the sheet", default=None)
_until = ContextVar("when the best there is has to do, how long it was looked for then", default=(math.inf, 0.0))
_meanwhile = ContextVar("[(when, what is done then to those who wait)]", default=())
SOON = 1.0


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
    now = time.monotonic()
    token = _until.set(min(_until.get(), (now + seconds, seconds)))
    try:
        yield
    finally:
        _until.reset(token)


@contextlib.contextmanager
def meanwhile(show):
    token = _meanwhile.set([(time.monotonic() + SOON, show)])
    try:
        yield
    finally:
        _meanwhile.reset(token)


def late(times=1.0):
    waiting = _meanwhile.get()
    if waiting and time.monotonic() > waiting[0][0]:
        waiting.pop()[1]()
    until, seconds = _until.get()
    return time.monotonic() > until + (times - 1.0) * seconds
