# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The workbench says for itself when an operation left something broken."""
import time

import FreeCAD as App
from hybriddesign import main_thread

from hybriddesign import log


NOTICE_TIMEOUT_MS = 30000


SLOW_SCAN_S = 0.050


SLOW_SKIP = 20

BROKEN, SLIPPED, TOUCHED = "broken", "slipped", "touched"


INVALID = "invalid"


PLANE_OFF = "plane"

CLEAN_COMMAND = "HD_CleanReferences"
COMPUTE_COMMAND = "HD_ComputeAll"


_states = {}


PREF_PATH = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF_NOTICE = "ReferenceHealthNotice"

_enabled_override = [None]


def _identity(obj):
    def read(attr):
        try:
            return getattr(obj, attr)
        except (ReferenceError, AttributeError):
            return None
    doc = read("Document")
    doc_name = None
    if doc is not None:
        try:
            doc_name = doc.Name
        except (ReferenceError, AttributeError):
            doc_name = None
    name = read("Name")
    label = read("Label")
    return (doc_name, name if name is not None else "?", label if label is not None else (name or "?"))


class Finding(tuple):
    __slots__ = ()

    def __new__(cls, kind, obj, message):
        return tuple.__new__(cls, (kind, _identity(obj), message))

    @property
    def kind(self):
        return self[0]

    @property
    def doc_name(self):
        return self[1][0]

    @property
    def name(self):
        return self[1][1]

    @property
    def object(self):
        doc = _live(self.doc_name) if self.doc_name else None
        if doc is None:
            return None
        try:
            return doc.getObject(self.name)
        except Exception:
            return None

    @property
    def label(self):
        obj = self.object
        if obj is not None:
            try:
                return obj.Label
            except (ReferenceError, AttributeError):
                pass
        return self[1][2]

    @property
    def message(self):
        return self[2]

    @property
    def key(self):
        return "%s:%s" % (self.kind, self.name)

    @property
    def short(self):
        label = self.label
        if self.kind == INVALID:
            return self.message
        if self.kind == BROKEN:
            return "%s points at geometry that moved" % label
        if self.kind == SLIPPED:
            return "%s has slid off the face it was drawn on" % label
        if self.kind == PLANE_OFF:
            return "%s stands off the plane it brings in" % label
        return "%s still needs recomputing" % label

    def __repr__(self):
        return "Finding(%s, %s)" % (self.kind, self.label)


class _State(object):
    def __init__(self):
        self.reported = set()
        self.notice = None
        self.findings = ()
        self.skip = 0
        self.last_scan_s = 0.0


def _name_of(doc):
    if isinstance(doc, str):
        return doc
    try:
        return doc.Name
    except (ReferenceError, AttributeError):
        return None


def _live(name):
    try:
        return App.listDocuments().get(name)
    except Exception:
        return None


def state(doc):
    name = _name_of(doc)
    if name is None:
        raise ReferenceError("the document is gone")
    st = _states.get(name)
    if st is None:
        st = _states[name] = _State()
    return st


def forget(doc_name):
    close_notice(doc_name)
    _states.pop(doc_name, None)


def enabled():
    if _enabled_override[0] is not None:
        return bool(_enabled_override[0])
    try:
        return App.ParamGet(PREF_PATH).GetBool(PREF_NOTICE, True)
    except Exception:
        return True


def set_enabled(value):
    App.ParamGet(PREF_PATH).SetBool(PREF_NOTICE, bool(value))


def scan(doc):
    from hybriddesign.ops import refs
    out = []
    try:
        for item in refs.broken_references(doc):
            kind = (SLIPPED if isinstance(item, refs.Slipped) else
                    PLANE_OFF if refs.is_plane_reference(item.binder) else BROKEN)
            out.append(Finding(kind, item.binder, item.message))
    except Exception as exc:
        log("the reference check failed: %s" % exc)
    try:
        from hybriddesign.ops import broken
        bad, touched = [], []
        for obj in doc.Objects:
            names = getattr(obj, "State", None) or []
            if "Invalid" in names or "Error" in names:
                bad.append(obj)
            elif "Touched" in names:
                touched.append(obj)

        causes = broken.roots(bad)
        invalid = [Finding(INVALID, o, broken.describe(o)) for o in causes]
        invalid += [Finding(INVALID, o, broken.describe(o)) for o in bad if all(o is not c for c in causes)]

        if bad:
            keys = set((o.Document.Name, o.Name) for o in bad)
            waiting = []
            for obj in touched:
                try:
                    if any((b.Document.Name, b.Name) in keys for b in obj.OutListRecursive):
                        waiting.append(obj)
                except Exception:
                    continue
            touched = [o for o in touched if all(o is not w for w in waiting)]
        out = invalid + out
        for obj in touched:
            out.append(Finding(TOUCHED, obj, "%s was left touched: what it feeds is out of date" % obj.Label))
    except Exception as exc:
        log("the recompute check failed: %s" % exc)
    return out


def repair_command(findings):
    for f in findings:
        if f.kind in (BROKEN, SLIPPED):
            return CLEAN_COMMAND
    if any(f.kind in (TOUCHED, PLANE_OFF) for f in findings):
        return COMPUTE_COMMAND
    return None


def notice_text(findings):
    if not findings:
        return ""
    head = findings[0].short
    if len(findings) == 1:
        return head
    return "%s (and %d more)" % (head, len(findings) - 1)


def after_operation(doc):
    if doc is None or not App.GuiUp or not enabled():
        return
    _prune()
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, lambda: check(doc))
    except Exception as exc:
        log("could not schedule the reference check: %s" % exc)


def check(doc, force=False):
    if not enabled() and not force:
        return []
    try:
        if not force and not _document_is_settled(doc):
            return []
        doc.Name
    except ReferenceError:
        return []
    st = state(doc)
    if st.skip > 0 and not force:
        st.skip -= 1
        return []
    started = time.perf_counter()
    findings = scan(doc)
    st.last_scan_s = time.perf_counter() - started
    if st.last_scan_s > SLOW_SCAN_S:
        st.skip = SLOW_SKIP
        log("the health check took %.1f ms on %s: skipping the next %d operations"
            % (st.last_scan_s * 1000.0, doc.Name, SLOW_SKIP))

    st.reported &= set(f.key for f in findings)
    fresh = [f for f in findings if f.key not in st.reported]
    if not fresh:
        return []

    st.reported |= set(f.key for f in fresh)
    st.findings = tuple(fresh)
    show_notice(doc, st.findings)
    return list(st.findings)


def _document_is_settled(doc):
    if getattr(doc, "Transacting", False):
        return False
    try:
        active = App.getActiveTransaction()
        if active and active[1]:
            return False
    except Exception:
        pass
    try:
        from hybriddesign.gui.panels import base as panels_base
        if panels_base.active_panel() is not None:
            return False
    except Exception:
        pass
    try:
        from PySide import QtWidgets
        app = QtWidgets.QApplication.instance()
        if app is not None and QtWidgets.QApplication.activeModalWidget() is not None:
            return False
    except Exception:
        pass
    try:
        import FreeCADGui as Gui
        if Gui.Control.activeDialog():
            return False
    except Exception:
        pass
    return True


def _prune():
    try:
        alive = set(App.listDocuments())
    except Exception:
        return
    for name in [n for n in _states if n not in alive]:
        forget(name)


def close_notice(doc):
    st = _states.get(_name_of(doc))
    if st is None or st.notice is None:
        return
    widget, timer = st.notice
    st.notice = None
    try:
        import FreeCADGui as Gui
        if timer is not None:
            timer.stop()
        bar = Gui.getMainWindow().statusBar()
        bar.removeWidget(widget)
        widget.setParent(None)
    except Exception as exc:
        log("could not remove the health notice: %s" % exc)


def show_notice(doc, findings):
    close_notice(doc)
    text = notice_text(findings)
    App.Console.PrintMessage("[HD] %s\n" % text)
    try:
        import FreeCADGui as Gui
        from PySide import QtCore, QtWidgets
    except Exception:
        return
    try:
        name = doc.Name
        bar = Gui.getMainWindow().statusBar()
        widget = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(widget)
        row.setContentsMargins(4, 0, 4, 0)
        label = QtWidgets.QLabel("[HD] %s" % text)
        label.setToolTip("\n".join(f.message for f in findings))
        row.addWidget(label)
        buttons = (("Show", show), ("Repair", repair)) if repair_command(findings) else (("Show", show),)
        for caption, slot in buttons:
            button = QtWidgets.QPushButton(caption)
            button.setObjectName("HDHealth_%s" % caption)
            button.clicked.connect(lambda _checked=False, s=slot: _on_click(name, s))
            row.addWidget(button)
        dismiss = QtWidgets.QPushButton("×")
        dismiss.setObjectName("HDHealth_Dismiss")
        dismiss.setToolTip("Do not mention this again until it is repaired")
        dismiss.clicked.connect(lambda _checked=False: _on_click(name, dismissed))
        row.addWidget(dismiss)
        bar.addWidget(widget)
        widget.show()
        timer = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: _on_click(name, dismissed))
        timer.start(NOTICE_TIMEOUT_MS)
        state(doc).notice = (widget, timer)
    except Exception as exc:
        state(doc).notice = None
        log("could not show the health notice: %s" % exc)


def _on_click(name, action):
    doc = _live(name)
    if doc is None:
        forget(name)
        log("the document the health notice belonged to is closed: the notice was removed")
        return []
    try:
        from hybriddesign.gui import review_journal
        review_journal.journal().add("notice", what=getattr(action, "__name__", "?"), doc=name)
    except Exception:
        pass
    return action(doc)


def show(doc):
    st = state(doc)
    for f in st.findings:
        App.Console.PrintWarning("[HD] %s\n" % f.message)
    try:
        import FreeCADGui as Gui
        Gui.Selection.clearSelection()
        for f in st.findings:
            if f.object is None:
                continue
            try:
                Gui.Selection.addSelection(doc.Name, f.name)
            except Exception:
                continue
    except Exception as exc:
        log("could not select what broke: %s" % exc)
    return list(st.findings)


def repair(doc):
    st = state(doc)
    findings = st.findings
    close_notice(doc)
    st.reported = set()
    name = repair_command(findings)
    if name is None:
        return list(findings)
    try:
        import FreeCADGui as Gui
        Gui.runCommand(name)
    except Exception as exc:
        log("%s could not be run: %s" % (name, exc))
        return []
    left = check(doc, force=True)
    if not left:
        App.Console.PrintMessage("[HD] %s repaired everything it found\n" % name)
    return left


def dismissed(doc):
    try:
        st = state(doc)
    except ReferenceError:
        _prune()
        return
    st.reported |= set(f.key for f in st.findings)
    close_notice(doc)


class _CloseWatcher(object):
    def slotDeletedDocument(self, doc):
        name = _name_of(doc)
        if name is not None:
            forget(name)


_watcher = None


def install():
    global _watcher
    if not App.GuiUp:
        return None
    if _watcher is None:
        watcher = _CloseWatcher()
        main_thread.add_app_observer(watcher)
        _watcher = watcher
    return _watcher


def uninstall():
    global _watcher
    if _watcher is not None:
        try:
            main_thread.remove_app_observer(_watcher)
        except Exception as exc:
            log("could not remove the health close watcher: %s" % exc)
        _watcher = None
