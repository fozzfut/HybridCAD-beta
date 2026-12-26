# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A dot and a comma mean the same thing in every HybridDesign number field."""
import FreeCAD as App

from PySide import QtGui, QtWidgets


def other_separator(widget):
    point = str(widget.locale().decimalPoint())
    return "," if point == "." else "."


def local_text(widget, text):
    point = str(widget.locale().decimalPoint())
    return text.replace(other_separator(widget), point)


class SeparatorValidator(QtGui.QValidator):
    def __init__(self, inner, widget):
        super().__init__(widget)
        self.inner = inner
        self.widget = widget

    def validate(self, text, pos):
        fixed = local_text(self.widget, text)
        if self.inner is None:
            return QtGui.QValidator.State.Acceptable, fixed, pos
        answer = self.inner.validate(fixed, pos)
        if isinstance(answer, tuple):
            state = answer[0]
            out = answer[1] if len(answer) > 1 and isinstance(answer[1], str) else fixed
            where = answer[2] if len(answer) > 2 else pos
            return state, out, where
        return answer, fixed, pos

    def fixup(self, text):
        fixed = local_text(self.widget, text)
        if self.inner is None:
            return fixed
        answer = self.inner.fixup(fixed)
        return fixed if answer is None else answer


def line_edit(widget):
    getter = getattr(widget, "lineEdit", None)
    edit = None
    if callable(getter):
        try:
            edit = getter()
        except Exception:
            edit = None
    if edit is None:
        edit = widget.findChild(QtWidgets.QLineEdit)
    return edit


def fix(widget):
    if widget is None or getattr(widget, "hd_decimals_fixed", False):
        return False
    try:
        edit = line_edit(widget)
        if edit is None:
            return False
        edit.setValidator(SeparatorValidator(edit.validator(), widget))
        widget.hd_decimals_fixed = True
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] both decimal separators not wired on %s (%s)\n"
                             % (type(widget).__name__, exc))
        return False


def fix_all(*widgets):
    return sum(1 for w in widgets if fix(w))
