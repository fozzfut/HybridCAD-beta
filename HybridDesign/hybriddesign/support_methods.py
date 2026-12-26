# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The donation methods of the SUPPORT PROJECT tab: one entry per payment service, nothing else to change."""
METHODS = (
    {
        "id": "Boosty",
        "name": "Boosty",
        "url": "https://boosty.to/fozzfut/donate?qr=true",
        "caption": ("Donate", "boosty.to/fozzfut"),
        "tooltip": "Support the project through Boosty: the Boosty donation QR code (boosty.to/fozzfut) as a tile "
                   "in the 3D view, ready to scan with a phone - a light plate, the dark code and caption padded on it "
                   "from their sketch",

        "qr": (
            "#######.#..#.#...##...#######",
            "#.....#.#.#..#..##.##.#.....#",
            "#.###.#.######.#..#...#.###.#",
            "#.###.#...#..#.#.#.#..#.###.#",
            "#.###.#.#...#....#.#..#.###.#",
            "#.....#..##.##..##....#.....#",
            "#######.#.#.#.#.#.#.#.#######",
            ".........#.#####....#........",
            "#..########...##.#..##..#.###",
            "#.#.##..#...#..#...#.#.##.##.",
            "#.....#.####...###........#..",
            ".##..#.##.##..#.#####.####..#",
            "#.#..#####.##..#..#.#.#.....#",
            ".##.#....###.######..########",
            "...##.##.##.####.#.#.#.#..#.#",
            ".#####.#.##.#..#...#.###..#.#",
            "#.#..###...##.#.#...##.#.#...",
            "#...##.##.#..#.######...#.##.",
            "##..#.##.####..#.#.#.....#..#",
            "###.##..#####.#.#.#...##.##..",
            "###...#.##..######..########.",
            "........###.#.##.##.#...##...",
            "#######.#.##..##...##.#.##...",
            "#.....#.####..#..#..#...#...#",
            "#.###.#.###..###...#######.#.",
            "#.###.#.###....####..#......#",
            "#.###.#...###.##.#..#..##.###",
            "#.....#..#.#....#.#..##..##.#",
            "#######.#.##...#...###.##....",
        ),
    },
)


def command_name(method):
    return "HD_Support_" + method["id"]


def by_command(name):
    return next((m for m in METHODS if command_name(m) == name), None)


def by_id(method_id):
    return next((m for m in METHODS if m["id"] == method_id), None)
