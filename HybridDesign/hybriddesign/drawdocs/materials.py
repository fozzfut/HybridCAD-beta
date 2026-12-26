# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Materials offered for the title block, as its field is to name them, with the density (g/cm3) the mass is counted with."""
MATERIALS = {
    "eskd": (
        ("Сталь 45 ГОСТ 1050-2013", 7.85),
        ("Сталь 20 ГОСТ 1050-2013", 7.85),
        ("Сталь 40Х ГОСТ 4543-2016", 7.85),
        ("Сталь 09Г2С ГОСТ 19281-2014", 7.85),
        ("Ст3сп ГОСТ 380-2005", 7.85),
        ("Сталь 12Х18Н10Т ГОСТ 5632-2014", 7.92),
        ("Д16Т ГОСТ 4784-2019", 2.77),
        ("АМг3 ГОСТ 4784-2019", 2.66),
        ("АМг6 ГОСТ 4784-2019", 2.65),
        ("АД31Т1 ГОСТ 4784-2019", 2.71),
        ("В95Т1 ГОСТ 4784-2019", 2.85),
        ("ЛС59-1 ГОСТ 15527-2004", 8.4),
    ),
    "iso": (
        ("S235JR EN 10025-2", 7.85),
        ("S355J2 EN 10025-2", 7.85),
        ("C45 EN ISO 683-1", 7.85),
        ("42CrMo4 EN ISO 683-2", 7.85),
        ("1.4301 EN 10088-3", 7.9),
        ("EN AW-6082 T6", 2.7),
        ("EN AW-5754", 2.67),
        ("EN AW-5083", 2.66),
        ("EN AW-7075 T6", 2.8),
        ("EN AW-2017A", 2.8),
        ("CuZn39Pb3 EN 12164", 8.5),
    ),
}


def offered(standard):
    return MATERIALS.get(standard) or MATERIALS["eskd"]


def density_of(name):
    return next((dict(rows)[name] for rows in MATERIALS.values() if name in dict(rows)), None)
