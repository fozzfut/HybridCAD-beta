# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Where a view's camera stands, and the move from one such pose to another."""
import FreeCAD as App


def pose(view):
    try:
        cam = view.getCameraNode()
        height = float(cam.height.getValue()) if hasattr(cam, "height") else None
        return (tuple(cam.orientation.getValue().getValue()), tuple(cam.position.getValue().getValue()),
                float(cam.focalDistance.getValue()), height)
    except Exception:
        return None


def put(cam, at):
    from pivy import coin
    q, pos, focal, height = at
    cam.orientation.setValue(coin.SbRotation(*q))
    cam.position.setValue(coin.SbVec3f(*pos))
    cam.focalDistance.setValue(focal)
    if height is not None and hasattr(cam, "height"):
        cam.height.setValue(height)


def duration_ms():
    try:
        return max(0, int(App.ParamGet("User parameter:BaseApp/Preferences/View").GetInt("AnimationDuration", 500)))
    except Exception:
        return 500


def _easing():
    from PySide import QtCore
    value = App.ParamGet("User parameter:BaseApp/Preferences/View").GetInt("NavigationAnimationEasingCurve", -1)
    try:
        if value >= 0:
            return QtCore.QEasingCurve(QtCore.QEasingCurve.Type(value))
    except Exception:
        pass
    return QtCore.QEasingCurve(QtCore.QEasingCurve.InOutCubic)


def stands_at(view, at, tol=1e-6):
    now = pose(view)
    if now is None:
        return False
    a = now[0] + now[1] + (now[2], now[3] or 0.0)
    b = at[0] + at[1] + (at[2], at[3] or 0.0)
    return max(abs(x - y) for x, y in zip(a, b)) <= tol * max(1.0, max(abs(y) for y in b))


_playing = [None]


def play(view, start, end):
    from pivy import coin
    from PySide import QtCore
    if _playing[0] is not None:
        _playing[0].stop()
        _playing[0] = None
    cam = view.getCameraNode()
    r0, r1 = coin.SbRotation(*start[0]), coin.SbRotation(*end[0])
    ahead = coin.SbVec3f(0, 0, -1)
    c0 = coin.SbVec3f(*start[1]) + r0.multVec(ahead) * start[2]
    c1 = coin.SbVec3f(*end[1]) + r1.multVec(ahead) * end[2]
    zoom = start[3] is not None and end[3] is not None
    animation = QtCore.QVariantAnimation()
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setDuration(duration_ms())
    animation.setEasingCurve(_easing())
    last = [start]

    def pose_at(u):
        r = coin.SbRotation.slerp(r0, r1, u)
        focal = start[2] + (end[2] - start[2]) * u
        centre = c0 + (c1 - c0) * u
        position = centre - r.multVec(ahead) * focal
        height = start[3] + (end[3] - start[3]) * u if zoom else start[3]
        return tuple(r.getValue()), tuple(position.getValue()), focal, height

    def stop(why=None):
        animation.stop()
        if _playing[0] is animation:
            _playing[0] = None
        if why:
            App.Console.PrintLog("[HD] the turn to the sketch stopped: %s\n" % why)

    def step(value):
        try:
            if not stands_at(view, last[0], 1e-5):
                stop()
                return
            u = float(value)
            put(cam, end if u >= 1.0 else pose_at(u))
            last[0] = pose(view)
        except Exception as exc:
            stop(exc)

    def finished():
        if _playing[0] is animation:
            _playing[0] = None
    animation.valueChanged.connect(step)
    animation.finished.connect(finished)
    _playing[0] = animation
    animation.start()
    return animation
