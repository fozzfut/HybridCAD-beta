# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The pastel palette, generated once, in a perceptual space, for the whole workbench."""
import colorsys
import math


COUNT = 12
LIGHT_L = 0.90
LIGHT_C = 0.068
DARK_L = 0.88
DARK_C = 0.082
FIRST_HUE = 25.0
MURKY_BAND = (95.0, 145.0)
MURKY_LIFT = 0.025

LIGHT_BACKGROUND = "#FFFFFF"
DARK_BACKGROUND = "#1B2226"


HATCH_ANGLES = (45.0, 135.0, 22.5, 112.5, 67.5, 157.5, 30.0, 120.0)


HATCH_SPACINGS = (1.0, 0.8, 1.25)

NAMES = ("apricot", "amber", "straw", "lime", "mint", "jade", "aqua", "sky",
         "blue", "iris", "orchid", "rose")


def _srgb_of_linear(value):
    if value <= 0.0031308:
        return 12.92 * value
    return 1.055 * (value ** (1.0 / 2.4)) - 0.055


def _linear_of_srgb(value):
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def oklab_to_linear_srgb(lightness, a, b):
    l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
    m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
    s_ = lightness - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    return (+4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def linear_srgb_to_oklab(red, green, blue):
    l = 0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue
    m = 0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue
    s = 0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue
    l_, m_, s_ = (value ** (1.0 / 3.0) if value > 0 else -((-value) ** (1.0 / 3.0))
                  for value in (l, m, s))
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def oklch_to_rgb(lightness, chroma, hue_deg):
    hue = math.radians(hue_deg)
    linear = oklab_to_linear_srgb(lightness, chroma * math.cos(hue), chroma * math.sin(hue))
    if any(value < -1e-4 or value > 1.0 + 1e-4 for value in linear):
        return None
    return tuple(min(1.0, max(0.0, _srgb_of_linear(min(1.0, max(0.0, value)))))
                 for value in linear)


def rgb_to_oklch(rgb):
    lightness, a, b = linear_srgb_to_oklab(*[_linear_of_srgb(value) for value in rgb])
    hue = math.degrees(math.atan2(b, a)) % 360.0
    return lightness, math.hypot(a, b), hue


def in_gamut(lightness, chroma, hue_deg, steps=64):
    for step in range(steps + 1):
        candidate = chroma * (steps - step) / float(steps)
        rgb = oklch_to_rgb(lightness, candidate, hue_deg)
        if rgb is not None:
            return rgb, candidate
    return (1.0, 1.0, 1.0), 0.0


def _build(lightness, chroma, count=COUNT, first_hue=FIRST_HUE):
    out = []
    for index in range(count):
        hue = (first_hue + index * 360.0 / count) % 360.0
        lift = MURKY_LIFT if MURKY_BAND[0] <= hue <= MURKY_BAND[1] else 0.0
        rgb, _used = in_gamut(min(0.98, lightness + lift), chroma, hue)
        out.append(rgb)
    return tuple(out)


LIGHT_COLOURS = _build(LIGHT_L, LIGHT_C)
DARK_COLOURS = _build(DARK_L, DARK_C)


PASTELS = tuple((NAMES[index % len(NAMES)], LIGHT_COLOURS[index], DARK_COLOURS[index])
                for index in range(COUNT))


def names():
    return tuple(entry[0] for entry in PASTELS)


def colours(dark=False):
    return tuple(entry[2] if dark else entry[1] for entry in PASTELS)


def colour(index, dark=False):
    return colours(dark)[index % len(PASTELS)]


def hex_of(rgb):
    return "#%02X%02X%02X" % tuple(int(round(max(0.0, min(1.0, value)) * 255)) for value in rgb)


def stable_index(key, count):
    data = key.encode("utf-8") if isinstance(key, str) else bytes(key)
    value = 0x811C9DC5
    for byte in data:
        value ^= byte
        value = (value * 0x01000193) & 0xFFFFFFFF
    return value % max(1, count)


def look(key, variants=None):
    variants = variants or (len(PASTELS), len(HATCH_ANGLES), len(HATCH_SPACINGS))
    combinations = variants[0] * variants[1] * variants[2]
    position = stable_index(key, combinations)
    colour_index = position % variants[0]
    position //= variants[0]
    angle_index = position % variants[1]
    position //= variants[1]
    return colour_index, angle_index, position % variants[2]


def looks(keys, neighbours=None):
    neighbours = neighbours or {}
    total = len(PASTELS) * len(HATCH_ANGLES) * len(HATCH_SPACINGS)
    chosen = {}
    for key in sorted(keys):
        taken = {chosen[other] for other in neighbours.get(key, ()) if other in chosen}
        start = stable_index(key, total)
        for offset in range(total):
            position = (start + offset) % total
            candidate = (position % len(PASTELS),
                         (position // len(PASTELS)) % len(HATCH_ANGLES),
                         (position // (len(PASTELS) * len(HATCH_ANGLES))) % len(HATCH_SPACINGS))
            if candidate not in taken:
                chosen[key] = candidate
                break
        else:
            chosen[key] = look(key)
    return chosen


def report():
    rows = []
    for name, light, dark in PASTELS:
        light_lch = rgb_to_oklch(light)
        dark_lch = rgb_to_oklch(dark)
        rows.append((name, hex_of(light), round(light_lch[0], 4), round(light_lch[1], 4),
                     round(light_lch[2], 1), hex_of(dark), round(dark_lch[0], 4),
                     round(dark_lch[1], 4), round(dark_lch[2], 1)))
    return rows


def luminance(rgb):
    channels = [_linear_of_srgb(max(0.0, min(1.0, value))) for value in rgb]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def rgb_of(hex_colour):
    hex_colour = hex_colour.lstrip("#")
    return tuple(int(hex_colour[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def hue_of(rgb):
    return colorsys.rgb_to_hsv(*rgb)[0] * 360.0
