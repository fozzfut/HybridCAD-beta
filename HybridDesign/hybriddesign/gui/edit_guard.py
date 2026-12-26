# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An object of one file edited in place in ANOTHER file's view leaves edit where it entered it."""
import FreeCAD as App
from hybriddesign import main_thread

try:
    import FreeCADGui as Gui
except ImportError:
    Gui = None

from hybriddesign.gui.provider_object import gui_document, provider_object


ATTACHMENTS = ("PartDesignGui::TaskDatumParameters", "PartGui::TaskAttacher")
POLL_MS = 200
_observer = None
_watched = {}
_timer = None
STATS = {"resets": 0}


def _log(msg):
    App.Console.PrintLog("[HD] edit guard: %s\n" % msg)


def _key(obj):
    return (obj.Document.Name, obj.Name)


def holder_of(obj):
    if obj is None:
        return None
    for name in list(App.listDocuments()):
        gdoc = gui_document(name)
        if gdoc is None:
            continue
        try:
            vp = gdoc.getInEdit()
        except Exception:
            continue
        held = provider_object(vp)
        if held is not None and _key(held) == _key(obj):
            return gdoc
    return None


def _dialog_open(holder):
    try:
        return bool(Gui.Control.activeDialog()) or Gui.Control.activeTaskDialog(holder) is not None
    except Exception:
        return bool(Gui.Control.activeDialog())


def task_dialog(obj, holder=None):
    holder = holder or holder_of(obj)
    if holder is None:
        return None
    for gdoc in (holder, gui_document(obj.Document.Name), None):
        try:
            dialog = Gui.Control.activeTaskDialog(gdoc) if gdoc is not None else Gui.Control.activeTaskDialog()
        except Exception:
            dialog = None
        if dialog is not None:
            return dialog
    return None


def dialog_of(obj, holder=None):
    dialog = task_dialog(obj, holder)
    return dialog.getDialogContent() if dialog is not None else []


def _arm(vobj):
    try:
        obj = provider_object(vobj)
        holder = holder_of(obj)
        if holder is None:
            return
        dialog = task_dialog(obj, holder)
        widgets = dialog.getDialogContent() if dialog is not None else []
        attachment = any(w.metaObject().className() in ATTACHMENTS for w in widgets)
        from hybriddesign.gui import occurrence_only
        occurrence_only.say_reach(obj, holder.Document)
        if holder.Document.Name != obj.Document.Name:
            if attachment:
                dialog.setDocumentName(obj.Document.Name)
        elif not attachment:
            return
        if not widgets:
            return
        name = holder.Document.Name
        _watched[name] = _key(obj)

        widgets[0].destroyed.connect(lambda *args: _later(name))
        _log("watching %s.%s, in edit in %s" % (obj.Document.Name, obj.Name, name))
    except Exception as exc:
        _log("edit not watched (%s)" % exc)


def _later(name):
    from PySide import QtCore
    QtCore.QTimer.singleShot(0, lambda: _finish(name))


def _finish(name):
    want = _watched.get(name)
    if want is None:
        return
    holder = gui_document(name) if name in App.listDocuments() else None
    if holder is None:
        _watched.pop(name, None)
        return
    held = provider_object(holder.getInEdit())
    if held is None or _key(held) != want:
        _watched.pop(name, None)
        return
    if _dialog_open(holder):
        _start_poll()
        return
    _watched.pop(name, None)
    STATS["resets"] += 1
    _log("dialog of %s.%s closed with the edit still open in %s: resetting it there" % (want[0], want[1], name))
    holder.resetEdit()


def _poll():
    for name in list(_watched):
        _finish(name)
    if not _watched and _timer is not None:
        _timer.stop()


def _start_poll():
    global _timer
    from PySide import QtCore
    if _timer is None:
        _timer = QtCore.QTimer()
        _timer.setInterval(POLL_MS)
        _timer.timeout.connect(_poll)
    if not _timer.isActive():
        _timer.start()


class _GuiObserver(object):
    def slotInEdit(self, vobj):
        try:
            from PySide import QtCore

            QtCore.QTimer.singleShot(0, lambda: _arm(vobj))
        except Exception as exc:
            _log("edit start not handled (%s)" % exc)

    def slotResetEdit(self, vobj):
        try:
            obj = provider_object(vobj)
            if obj is None:
                return
            for name, want in list(_watched.items()):
                if want == _key(obj):
                    _watched.pop(name, None)
        except Exception as exc:
            _log("edit end not handled (%s)" % exc)

    def slotDeletedDocument(self, gdoc):
        try:
            _watched.pop(gdoc.Document.Name, None)
        except Exception:
            pass


def start():
    global _observer
    if Gui is None or _observer is not None:
        return
    _observer = _GuiObserver()
    main_thread.add_gui_observer(_observer)


def stop():
    global _observer
    if _observer is not None:
        try:
            main_thread.remove_gui_observer(_observer)
        except Exception:
            pass
        _observer = None
    _watched.clear()
    if _timer is not None:
        _timer.stop()
