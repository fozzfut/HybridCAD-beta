# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A number field of a panel takes a formula with the parameters of the design: 'width / 2 + 3'."""
import FreeCAD as App
import FreeCADGui as Gui

from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.gui import decimals
from hybriddesign.ops import driven

SAME = 1e-9
LEAVING = (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab)
LONGEST = 24


def value(box):
    number, kept = float(box.property("rawValue")), getattr(box, "hd_formula", None)
    return kept if kept is not None and abs(kept - number) <= SAME else number


def put(box, number):
    box.hd_formula = number if isinstance(number, driven.Driven) and getattr(box, "hd_keeps", False) else None
    box.hd_putting = True
    try:
        box.setProperty("rawValue", float(number))
    finally:
        box.hd_putting = False
    _show(box)


def take(box):
    edit = decimals.line_edit(box)
    if edit is None or not getattr(box, "hd_typed", False):
        return True
    box.hd_typed = False
    if edit.hasAcceptableInput():
        return True
    from hybriddesign.gui.panels import base
    panel = base.active_panel()
    if panel is None:
        return True
    text = driven.bare(panel.doc, edit.text().strip())
    unit = str(box.property("unit"))
    unit = "deg" if unit.startswith(("deg", "\u00b0")) else "mm" if unit else ""
    try:
        names = driven.names_in(panel.doc, text)
        number = driven.read(panel.doc, text, unit) if names else _plain(text)
        low, high = float(box.property("minimum")), float(box.property("maximum"))
        if not low <= number <= high:
            raise HDError("%s is %g, which does not fit here" % (text, number))
    except HDError as exc:
        box.hd_typed = True
        panel.set_status("%s. %s" % (exc.message.rstrip("."), exc.hint) if exc.hint else exc.message, error=True)
        return False
    if names and not getattr(box, "hd_keeps", False):
        put(box, float(number))
        from hybriddesign.gui import commands
        commands.answer("%s = %g now: this field takes the number and does not follow the parameters" % (text, number))
        return True
    put(box, number)
    return True


def named(text, unit):
    from hybriddesign.gui.panels import base
    panel = base.active_panel()
    if panel is None:
        return None
    text = driven.bare(panel.doc, text.strip())
    if not driven.names_in(panel.doc, text):
        return None
    try:
        return driven.read(panel.doc, text, unit)
    except HDError as exc:
        raise ValueError(exc.message)


def _plain(text):
    try:
        got = App.Units.Quantity(text.replace(",", "."))
        return float(got.Value)
    except Exception:
        raise HDError("%s is not understood" % text, "Type a number, or a formula with names from Parameters")


def keep(*boxes):
    for box in boxes:
        box.hd_keeps = True


def take_all(form):
    return all([take(box) for box in form.findChildren(QtWidgets.QAbstractSpinBox) if hasattr(box, "hd_typed")])


def show_all(form):
    for box in form.findChildren(QtWidgets.QAbstractSpinBox):
        if getattr(box, "hd_formula", None) is not None:
            _show(box)


def _label(box):
    parent = box.parentWidget()
    forms = parent.findChildren(QtWidgets.QFormLayout) if parent is not None else []
    return next((label for label in (form.labelForField(box) for form in forms) if label is not None), None)


def _show(box):
    label = _label(box)
    if label is None:
        return
    kept = value(box)
    formula = getattr(kept, "formula", "")
    short = formula if len(formula) <= LONGEST else formula[:LONGEST - 1] + "\u2026"
    text = label.text().split("\n")[0] + ("\n= " + short if formula else "")
    if text != label.text():
        label.setText(text)
        label.setToolTip("= " + formula if formula else "")


def _typed(box):
    box.hd_typed, box.hd_formula = True, None
    _show(box)


def _changed(box):
    if not box.hd_putting and box.hd_formula is not None and not box.hd_typed:
        QtCore.QTimer.singleShot(0, lambda: _still_there(box))


def _still_there(box):
    try:
        if box.hd_formula is not None and abs(box.hd_formula - float(box.property("rawValue"))) > SAME:
            box.hd_formula = None
        _show(box)
    except RuntimeError:
        pass


def _enter(box):
    try:
        kept, edit = value(box), decimals.line_edit(box)
        if isinstance(kept, driven.Driven) and edit is not None and box.hasFocus():
            box.hd_putting = True
            edit.setText(kept.formula)
            edit.selectAll()
            box.hd_typed = True
    except RuntimeError:
        pass
    finally:
        box.hd_putting = False


class _Leave(QtCore.QObject):
    def eventFilter(self, box, event):
        kind = event.type()
        try:
            if kind == QtCore.QEvent.FocusOut and event.reason() != QtCore.Qt.ActiveWindowFocusReason \
                    or kind == QtCore.QEvent.KeyPress and event.key() in LEAVING:
                if not take(box) and kind == QtCore.QEvent.KeyPress:
                    return True
            elif kind == QtCore.QEvent.FocusIn and event.reason() != QtCore.Qt.ActiveWindowFocusReason:
                QtCore.QTimer.singleShot(0, lambda: _enter(box))
        except RuntimeError:
            pass
        except Exception as exc:
            App.Console.PrintLog("[HD] the text of a number field was not read: %s\n" % exc)
        return False


class _LeaveNative(QtCore.QObject):
    def eventFilter(self, box, event):
        kind = event.type()
        try:
            if kind == QtCore.QEvent.FocusOut and event.reason() != QtCore.Qt.ActiveWindowFocusReason \
                    or kind == QtCore.QEvent.KeyPress and event.key() in LEAVING:
                return not take_native(box) and kind == QtCore.QEvent.KeyPress
        except RuntimeError:
            pass
        except Exception as exc:
            App.Console.PrintLog("[HD] the text of a field of FreeCAD was not read: %s\n" % exc)
        return False


def take_native(box):
    edit, path = decimals.line_edit(box), str(box.property("binding") or "").lstrip(".")
    gdoc = Gui.editDocument()
    obj = gdoc.getInEdit().Object if gdoc is not None and gdoc.getInEdit() is not None else None
    if edit is None or edit.isReadOnly() or obj is None or path.split(".")[0].split("[")[0] not in obj.PropertiesList:
        return True
    doc = obj.Document
    text = driven.bare(doc, edit.text().strip())
    if not driven.names_in(doc, text):
        return True
    unit = str(box.property("unit") or "")
    try:
        number = driven.read(doc, text, "deg" if unit in ("deg", "\u00b0") else "mm" if unit else "")
        obj.setExpression(path, driven.expression(doc, number.formula))
    except Exception as exc:
        why = "%s. %s" % (exc.message.rstrip("."), exc.hint) if isinstance(exc, HDError) else str(exc).split("\n")[0]
        QtWidgets.QToolTip.showText(box.mapToGlobal(QtCore.QPoint(0, box.height())), why, box)
        App.Console.PrintWarning("[HD] %s\n" % why)
        return False
    return True


_native, _watching = [], [False]


def _focused(_old, now):
    try:
        if now is None or not now.inherits("Gui::QuantitySpinBox") or now.property("hdFormula") or hasattr(now, "hd_typed") \
                or not now.property("binding"):
            return
        if not _native:
            _native.append(_LeaveNative())
        now.setProperty("hdFormula", True)
        now.installEventFilter(_native[0])
    except RuntimeError:
        pass


def watch():
    if not _watching[0]:
        QtWidgets.QApplication.instance().focusChanged.connect(_focused)
        _watching[0] = True


def unwatch():
    if _watching[0]:
        QtWidgets.QApplication.instance().focusChanged.disconnect(_focused)
        _watching[0] = False


_leave = []


def fix(box):
    edit = decimals.line_edit(box)
    box.hd_formula, box.hd_typed, box.hd_putting = None, False, False
    if edit is None:
        return
    edit.textEdited.connect(lambda _text: _typed(box))
    edit.textChanged.connect(lambda _text: _changed(box))
    if not _leave:
        _leave.append(_Leave())
    box.installEventFilter(_leave[0])
