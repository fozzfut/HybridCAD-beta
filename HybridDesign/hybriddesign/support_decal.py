# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The donation decal of the SUPPORT PROJECT tab as plain geometry: no FreeCAD import, tested headless."""
DARK = "#"
LIGHT = "."


CHAMFER = 0.04


def matrix_from_dark(dark):
    height = len(dark)
    width = len(dark[0]) if height else 0
    cols = sorted({c for row in dark for c in range(1, width) if row[c] != row[c - 1]})
    rows = sorted({r for c in range(width) for r in range(1, height) if dark[r][c] != dark[r - 1][c]})
    if not cols or not rows:
        raise ValueError("no dark pixels: not a QR code")
    n = len(cols) - 1
    if n != len(rows) - 1 or n < 21 or (n - 21) % 4:
        raise ValueError("%d x %d module boundaries: not a QR code" % (len(cols), len(rows)))
    for edges in (cols, rows):
        sizes = [b - a for a, b in zip(edges, edges[1:])]
        if max(sizes) - min(sizes) > 1:
            raise ValueError("module sizes %d..%d px: the image is not a sharp QR code" % (min(sizes), max(sizes)))
    out = []
    for i in range(n):
        line = []
        for j in range(n):
            block = {dark[r][c] for r in range(rows[i], rows[i + 1]) for c in range(cols[j], cols[j + 1])}
            if len(block) != 1:
                raise ValueError("module (%d, %d) is not one colour: the image is blurred" % (i, j))
            line.append(DARK if block.pop() else LIGHT)
        out.append("".join(line))

    for r in range(height):
        for c in range(width):
            if dark[r][c] and not (rows[0] <= r < rows[-1] and cols[0] <= c < cols[-1]):
                raise ValueError("dark pixel (%d, %d) outside the code" % (r, c))
    return tuple(out)


def _bch_format(data5):
    value = data5 << 10
    for bit in range(14, 9, -1):
        if value & (1 << bit):
            value ^= 0x537 << (bit - 10)
    return (data5 << 10) | value


def format_info_ok(matrix):
    n = len(matrix)
    dark = lambda r, c: matrix[r][c] == DARK
    cells = [(8, c) for c in (0, 1, 2, 3, 4, 5, 7, 8)] + [(r, 8) for r in (7, 5, 4, 3, 2, 1, 0)]
    word = 0
    for r, c in cells:
        word = (word << 1) | (1 if dark(r, c) else 0)
    word ^= 0x5412

    copy_cells = [(r, 8) for r in range(n - 1, n - 8, -1)] + [(8, c) for c in range(n - 8, n)]
    copy = 0
    for r, c in copy_cells:
        copy = (copy << 1) | (1 if dark(r, c) else 0)
    copy ^= 0x5412
    return word == _bch_format(word >> 10) and copy == word


def finders_ok(matrix):
    n = len(matrix)
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        for r in range(7):
            for c in range(7):
                ring = max(abs(r - 3), abs(c - 3))
                want = DARK if ring in (0, 1, 3) else LIGHT
                if matrix[r0 + r][c0 + c] != want:
                    return False
    return True


def outline_loops(matrix, chamfer=CHAMFER):
    n = len(matrix)
    dark = lambda r, c: 0 <= r < n and 0 <= c < n and matrix[r][c] == DARK
    outgoing = {}
    for r in range(n):
        for c in range(n):
            if not dark(r, c):
                continue
            y0, y1 = n - r - 1, n - r
            for (a, b), neighbour in ((((c, y0), (c + 1, y0)), (r + 1, c)),
                                      (((c + 1, y0), (c + 1, y1)), (r, c + 1)),
                                      (((c + 1, y1), (c, y1)), (r - 1, c)),
                                      (((c, y1), (c, y0)), (r, c - 1))):
                if not dark(*neighbour):
                    outgoing.setdefault(a, []).append(b)
    pinched = {v for v, ends in outgoing.items() if len(ends) > 1}
    loops = []
    while outgoing:
        first = next(iter(outgoing))
        second = outgoing[first].pop(0)
        if not outgoing[first]:
            del outgoing[first]
        points = [first]
        here, came = second, (second[0] - first[0], second[1] - first[1])
        while True:
            ends = list(outgoing.get(here, ()))
            if here == first:
                ends.append(second)
            if len(ends) == 1:
                nxt = ends[0]
            else:
                left = (here[0] - came[1], here[1] + came[0])
                if left not in ends:
                    raise ValueError("no left turn at %r" % (here,))
                nxt = left
            if here == first and nxt == second:
                break
            outgoing[here].remove(nxt)
            if not outgoing[here]:
                del outgoing[here]
            points.append(here)
            came = (nxt[0] - here[0], nxt[1] - here[1])
            here = nxt
        loops.append(_cut_pinches(_merge_collinear(points), pinched, chamfer))
    return loops


def _merge_collinear(points):
    out = []
    count = len(points)
    for i, p in enumerate(points):
        a, b = points[i - 1], points[(i + 1) % count]
        if (p[0] - a[0]) * (b[1] - p[1]) - (p[1] - a[1]) * (b[0] - p[0]) != 0:
            out.append(p)
    return out


def _cut_pinches(points, pinched, chamfer):
    if not chamfer:
        return [(float(x), float(y)) for x, y in points]
    out = []
    count = len(points)
    for i, p in enumerate(points):
        if p not in pinched:
            out.append((float(p[0]), float(p[1])))
            continue
        a, b = points[i - 1], points[(i + 1) % count]
        din = _unit(a, p)
        dout = _unit(p, b)
        out.append((p[0] - chamfer * din[0], p[1] - chamfer * din[1]))
        out.append((p[0] + chamfer * dout[0], p[1] + chamfer * dout[1]))
    return out


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = (dx * dx + dy * dy) ** 0.5
    return dx / length, dy / length


def loop_area(points):
    total = 0.0
    for i, (x0, y0) in enumerate(points):
        x1, y1 = points[(i + 1) % len(points)]
        total += x0 * y1 - x1 * y0
    return total / 2.0


def segment_count(loops):
    return sum(len(loop) for loop in loops)
