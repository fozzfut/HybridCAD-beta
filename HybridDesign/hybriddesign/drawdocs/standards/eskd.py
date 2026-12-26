# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""ESKD: the standard the planner thinks in."""
class Standard(object):
    key, label = "eskd", "ESKD"
    language = "ru-RU"

    sizes = (2.5, 3.5, 5, 7, 10, 14, 20)
    head = 14
    spaced = True
    origin = "dot"
    absent = ("tolerances",)
    _blocks = {"drawing": (185, 55), "text1": (185, 40), "text2": (185, 15)}

    @staticmethod
    def frame(w, h):
        return 20, 5, w - 5, h - 5

    def block(self, kind="drawing"):
        return self._blocks[kind]

    def draw_frame(self, sheet):
        sheet.eskd_frame()

    def roughness(self, sheet, **sign):
        sheet.roughness_corner(**sign)

    def hatching(self, material):
        return material

    def finish(self, page):
        pass

    def say(self, text):
        return text

    def propose(self, card):
        return dict(card)

    def false(self, said):
        return []

    def left(self, pages):
        return []

    def finding(self, text):
        return text
