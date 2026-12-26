# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Is a part closed, and do its triangles show its outer side? The proof gui/one_side.py lights a part by."""
def closed(shape):
    if shape is None or shape.isNull():
        return None
    solids = shape.Solids
    faces = [s.countElement("Face") for s in solids]
    if not solids or sum(faces) != shape.countElement("Face"):
        return None
    return faces if all(shell.isClosed() for s in solids for shell in s.Shells) else None


def outward(solids, v, i, p):
    import numpy as np
    if v is None or i is None or p is None or len(i) < 16 or len(i) % 4 or int(p.sum()) != len(i) // 4:
        return False
    corners = np.asarray(v, dtype=np.float64)[np.asarray(i).reshape(-1, 4)[:, :3]]
    corners = corners - corners.reshape(-1, 3).mean(axis=0)
    volume = np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])) / 6.0
    ends = np.concatenate([[0], np.cumsum(np.asarray(p, dtype=np.int64))])
    at = 0
    for faces in solids:
        if at + faces >= len(ends):
            return False
        part = volume[ends[at]:ends[at + faces]]
        if not part.sum() > 1e-6 * np.abs(part).sum():
            return False
        at += faces
    return at == len(ends) - 1


def proved(shape, data):
    solids = closed(shape)
    return solids is not None and outward(solids, data.get("v"), data.get("i"), data.get("p"))
