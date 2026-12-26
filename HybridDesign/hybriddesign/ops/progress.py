# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a long operation is doing right now, for whoever shows it; ops never import Qt."""
import contextlib

from hybriddesign import HDError, log

_listeners = []


def report(text):
    log(text)
    for listener in list(_listeners):
        try:
            listener(text)
        except Exception as exc:
            log("progress listener failed: %s" % exc)


class Cancelled(HDError):
    pass


class Pause(object):
    __slots__ = ("stage",)

    def __init__(self, stage):
        self.stage = stage


def run_steps(steps):
    try:
        while True:
            next(steps)
    except StopIteration as stop:
        return stop.value


_checkers = []


def checkpoint():
    for checker in list(_checkers):
        checker()


@contextlib.contextmanager
def cancellable(checker):
    _checkers.append(checker)
    try:
        yield
    finally:
        try:
            _checkers.remove(checker)
        except ValueError:
            pass


@contextlib.contextmanager
def listening(listener):
    _listeners.append(listener)
    try:
        yield
    finally:
        try:
            _listeners.remove(listener)
        except ValueError:
            pass
