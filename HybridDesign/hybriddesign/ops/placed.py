# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A body of ANOTHER file as an assembly shows it: the body and the placement that carries its file into the frame an operation works in."""
import FreeCAD as App

from hybriddesign.ops import geometry

TOL = 1e-9


class Placed(object):
    __slots__ = ("body", "frame", "where", "occurrence")

    def __init__(self, body, frame, where="", occurrence=None):
        object.__setattr__(self, "body", body)
        object.__setattr__(self, "frame", App.Placement(frame))
        object.__setattr__(self, "where", where or "")

        object.__setattr__(self, "occurrence", occurrence)

    def getGlobalPlacement(self):
        return self.frame.multiply(geometry.global_placement(self.body))

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "body"), name)

    def __repr__(self):
        return "Placed(%s#%s, %s%s)" % (self.body.Document.Name, self.body.Name, self.frame,
                                       (", " + self.where) if self.where else "")


class Plain(object):
    __slots__ = ("obj", "Shape")

    def __init__(self, obj, shape):
        object.__setattr__(self, "obj", obj)
        object.__setattr__(self, "Shape", shape)

    def getGlobalPlacement(self):
        return App.Placement(self.Shape.Placement)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "obj"), name)

    def __repr__(self):
        return "Plain(%s#%s)" % (self.obj.Document.Name, self.obj.Name)


def is_plain(obj):
    return isinstance(obj, Plain)


def is_placed(obj):
    return isinstance(obj, Placed)


def body_of(obj):
    return obj.body if isinstance(obj, Placed) else obj


def is_identity(placement, tol=TOL):
    p = App.Placement(placement)
    if p.Base.Length > tol:
        return False
    q = p.Rotation.Q
    return min(sum((a - b) ** 2 for a, b in zip(q, (0, 0, 0, 1))),
               sum((a + b) ** 2 for a, b in zip(q, (0, 0, 0, 1)))) ** 0.5 <= tol


def same(a, b, tol=1e-7):
    ba, bb = body_of(a), body_of(b)
    if ba is not bb:
        return False
    fa = a.frame if isinstance(a, Placed) else App.Placement()
    fb = b.frame if isinstance(b, Placed) else App.Placement()
    return is_identity(fa.inverse().multiply(fb), tol)
