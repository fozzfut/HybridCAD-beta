# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a Shell asks a worker process before the window does it itself: the kernel calls it cannot trust to come back (shell.WAYS_S), and the advice of a refusal (shell.ADVICE_S)."""
import FreeCAD as App

from hybriddesign.gui import compute_pool
from hybriddesign.ops import shell

FREE_S = 10.0


def ask(base, request):
    try:
        future = compute_pool.submit("shell_walls", {"base": base}, request, limit=shell.ADVICE_S, urgent=True)
        answer = future.result(timeout=shell.ADVICE_S)
    except TimeoutError:
        compute_pool.pool().withdraw(future)
        App.Console.PrintLog("[HD] Shell: no answer about a thinner wall in %g s\n" % shell.ADVICE_S)
        return shell.LATE
    except Exception as exc:
        App.Console.PrintLog("[HD] Shell: the worker was not asked for a thinner wall: %s\n" % exc)
        return None
    if not answer.get("ok"):
        App.Console.PrintLog("[HD] Shell: the worker did not look for a thinner wall: %s\n" % answer.get("error"))
        return shell.DIED if answer.get("died") else shell.LATE if answer.get("late") else None
    return answer


def try_way(base, request, seconds):
    try:
        future = compute_pool.submit("shell_way", {"base": base}, request, limit=seconds, urgent=True)
        if not future.taken.wait(FREE_S) and compute_pool.pool().withdraw(future):
            App.Console.PrintLog("[HD] Shell: no worker was free in %g s\n" % FREE_S)
            return shell.BUSY
        answer = future.result(timeout=seconds + FREE_S)
    except TimeoutError:
        return shell.BUSY if compute_pool.pool().withdraw(future) else shell.LATE
    except Exception as exc:
        App.Console.PrintLog("[HD] Shell: no worker was asked: %s\n" % exc)
        return False
    if answer.get("late"):
        App.Console.PrintLog("[HD] Shell: way %d of a %g mm wall had not ended after %g s\n"
                             % (request["way"], request["value"], seconds))
        return shell.LATE
    if answer.get("died"):
        App.Console.PrintLog("[HD] Shell: the worker ended over way %d of a %g mm wall\n" % (request["way"], request["value"]))
        return shell.DIED
    if not answer.get("ok"):
        App.Console.PrintLog("[HD] Shell: the worker did not try: %s\n" % answer.get("error"))
        return False
    return answer["why"]


def install():
    shell.advice_elsewhere = ask
    shell.try_elsewhere = try_way


def warm():
    try:
        compute_pool.pool().warm()
    except Exception as exc:
        App.Console.PrintLog("[HD] Shell: no worker was started ahead: %s\n" % exc)
