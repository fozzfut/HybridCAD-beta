# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Section hatching the way drawings do it: the patterns, and the rules for handing them out."""
import math

SIZE = 128
PERIOD = 16
WIDTH = 4.0
INK = 0.15
PAPER = 255.0

DEFAULT = "metal"
THIN_MM = 2.0


def _value(dark, coverage):
    coverage = max(0.0, min(1.0, coverage))
    return int(round(PAPER * (1.0 - coverage) + dark * coverage))


def _line_coverage(distance, half_width):
    if distance <= half_width - 0.5:
        return 1.0
    if distance >= half_width + 0.5:
        return 0.0
    return (half_width + 0.5) - distance


def _diagonal_distance(row, column, period):
    phase = (row + column) % period
    return min(phase, period - phase) / math.sqrt(2.0)


def _anti_diagonal_distance(row, column, period):
    phase = (row - column) % period
    return min(phase, period - phase) / math.sqrt(2.0)


def _metal(row, column, period, width):
    return _line_coverage(_diagonal_distance(row, column, period), width / 2.0)


def _non_metal(row, column, period, width):
    return max(_line_coverage(_diagonal_distance(row, column, period), width / 2.0),
               _line_coverage(_anti_diagonal_distance(row, column, period), width / 2.0))


def _glass(row, column, period, width):
    coverage = _line_coverage(_diagonal_distance(row, column, period), width / 2.0)
    if coverage <= 0.0:
        return 0.0
    along = (row - column) % (period * 2)
    return coverage if along < period * 1.1 else 0.0


def _wood(row, column, period, width):
    wave = math.sin((row + column) * math.pi / (period * 2.0)) * period * 0.30
    phase = (row + column + wave) % period
    distance = min(phase, period - phase) / math.sqrt(2.0)
    return _line_coverage(distance, width / 2.6)


def _concrete(row, column, period, width):
    coverage = 0.0
    for offset_row, offset_column, radius in ((0.28, 0.16, 1.6), (0.62, 0.71, 1.3),
                                              (0.14, 0.78, 1.1), (0.85, 0.35, 1.5)):
        centre_row = offset_row * period
        centre_column = offset_column * period
        dy = ((row % period) - centre_row)
        dx = ((column % period) - centre_column)
        coverage = max(coverage, _line_coverage(math.hypot(dx, dy), radius))

    if (row // period + column // period) % 3 == 0:
        local_row, local_column = row % period, column % period
        if local_row > period * 0.55 and abs(local_column - period * 0.5) < (local_row - period * 0.55):
            coverage = 1.0
    return coverage


def _liquid(row, column, period, width):
    phase = row % period
    return _line_coverage(min(phase, period - phase), width / 2.0)


def _solid(_row, _column, _period, _width):
    return 1.0


PATTERNS = {
    "metal": {"function": _metal, "label": "Metal", "standard": "GOST 2.306 / ANSI Y14.2",
              "fixed_angle": None},
    "non_metal": {"function": _non_metal, "label": "Plastic, rubber, non-metal",
                  "standard": "GOST 2.306", "fixed_angle": None},
    "glass": {"function": _glass, "label": "Glass", "standard": "GOST 2.306",
              "fixed_angle": None},
    "wood": {"function": _wood, "label": "Wood", "standard": "GOST 2.306", "fixed_angle": None},
    "concrete": {"function": _concrete, "label": "Concrete", "standard": "GOST 2.306",
                 "fixed_angle": 0.0},
    "liquid": {"function": _liquid, "label": "Liquid", "standard": "GOST 2.306",
               "fixed_angle": 0.0},
    "solid": {"function": _solid, "label": "Thin section (filled)",
              "standard": "GOST 2.306 / ISO 128-50", "fixed_angle": 0.0},
}
NAMES = tuple(sorted(PATTERNS))


def labels():
    return {name: PATTERNS[name]["label"] for name in NAMES}


def fixed_angle(name):
    return PATTERNS.get(name, PATTERNS[DEFAULT])["fixed_angle"]


TILE_ANGLES = {"metal": 135.0, "non_metal": 135.0, "glass": 135.0, "wood": 135.0,
               "concrete": 0.0, "liquid": 0.0, "solid": 0.0}


def tile_angle(name):
    return TILE_ANGLES.get(name, TILE_ANGLES[DEFAULT])


def line_spacing(name, period=PERIOD):
    angle = tile_angle(name) % 90.0
    return period / math.sqrt(2.0) if abs(angle - 45.0) < 1e-6 else float(period)


def tile(name=DEFAULT, size=SIZE, period=PERIOD, width=WIDTH, ink=INK):
    if size % period:
        raise ValueError("a period of %d does not divide a tile of %d: it would seam"
                         % (period, size))
    function = PATTERNS.get(name, PATTERNS[DEFAULT])["function"]
    dark = PAPER * max(0.0, min(1.0, ink))
    raw = bytearray()
    for row in range(size):
        for column in range(size):
            raw.append(_value(dark, function(row, column, period, width)))
    return bytes(raw)


def seam_error(name=DEFAULT, size=SIZE, period=PERIOD, width=WIDTH, ink=INK):
    function = PATTERNS.get(name, PATTERNS[DEFAULT])["function"]
    dark = PAPER * max(0.0, min(1.0, ink))
    worst = 0
    for index in range(size):
        across = abs(_value(dark, function(index, size, period, width))
                     - _value(dark, function(index, 0, period, width)))
        down = abs(_value(dark, function(size, index, period, width))
                   - _value(dark, function(0, index, period, width)))
        worst = max(worst, across, down)
    return worst


def coverage(name=DEFAULT, size=SIZE, period=PERIOD, width=WIDTH):
    function = PATTERNS.get(name, PATTERNS[DEFAULT])["function"]
    total = 0.0
    for row in range(size):
        for column in range(size):
            total += max(0.0, min(1.0, function(row, column, period, width)))
    return total / float(size * size)


OPPOSITE = {45.0: 135.0, 135.0: 45.0, 22.5: 112.5, 112.5: 22.5, 67.5: 157.5, 157.5: 67.5,
            30.0: 120.0, 120.0: 30.0}


def assign_angles(keys, neighbours, angles, first_of):
    chosen = {}
    for key in sorted(keys):
        taken = {chosen[other] for other in neighbours.get(key, ()) if other in chosen}
        wanted = first_of(key)
        if wanted not in taken:
            chosen[key] = wanted
            continue
        opposite = OPPOSITE.get(wanted)
        if opposite is not None and opposite not in taken:
            chosen[key] = opposite
            continue
        free = [angle for angle in angles if angle not in taken]
        chosen[key] = free[0] if free else wanted
    return chosen
