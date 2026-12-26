# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Temporary meshes with explicit accuracy, isolated from a document's display mesh."""
def polyline(edge, linear, angular=0.25):
    try:
        points = edge.discretize(Angular=angular, Curvature=linear) if edge.Length > linear else ()
    except Exception:
        points = ()
    return points if len(points) > 1 else [v.Point for v in edge.Vertexes]


def triangulate(shape, linear, angular=0.25):
    if shape.isNull() or not shape.Faces:
        return [], []
    scratch = shape.copy(False, False)
    origin = scratch.BoundBox.Center
    scratch.translate(-origin)
    try:
        import MeshPart
        mesh = MeshPart.meshFromShape(Shape=scratch, LinearDeflection=linear,
                                      AngularDeflection=angular, Relative=False)
        points, triangles = mesh.Topology
        if not points or not triangles:
            raise ValueError("no triangles from a nonempty face shape")
    except Exception:
        points, triangles = scratch.tessellate(linear)
    return [point + origin for point in points], triangles
