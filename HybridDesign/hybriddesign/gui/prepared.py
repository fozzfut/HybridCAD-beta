# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Prepared copies for Make Independent: a part file's copy opened beforehand, while the user does nothing, so that Make Independent (and a Cut through a shared part, which makes the copies) takes it instead of opening the file then."""
import ctypes
import os
import re
import shutil
import tempfile
import time
import zipfile

import FreeCAD as App

from hybriddesign import log

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "PreparedCopies"
KEY_PER_FILE = "PreparedCopiesPerFile"
MIN_BYTES = 100 * 1024
IDLE_S = 1.5


ACTIVE_IDLE_S = 8.0
FRONT_MS = 400.0
MS_PER_MB = 1500.0
TICK_MS = 400


REST_S = 10.0
SUFFIX = "_hdprep"
LINK_TYPES = ("App::Link", "App::LinkPython")
_XLINK_FILE = re.compile(r'<XLink file="([^"]+)"')

_ready = {}
_leaf = {}
_took = {}
_spoiled = set()
_state = {"timer": None, "observer": None, "count": 0, "cursor": None, "cursor_at": 0.0, "own": 0, "ms_per_mb": MS_PER_MB,
          "rested": (None, 0.0)}
STATS = {"prepared": 0, "taken": 0, "dropped": 0, "failed": 0, "prepare_ms": [], "take_ms": []}


def enabled():
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))


def per_file():
    return max(1, App.ParamGet(PARAM).GetInt(KEY_PER_FILE, 1))


def folder():
    return os.path.join(tempfile.gettempdir(), "HybridDesign-prepared", str(os.getpid()))


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def _fwd(path):
    return os.path.abspath(path).replace("\\", "/")


def signature(path):
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


class Ready(object):
    def __init__(self, doc, staging, source, sig):
        self.name = doc.Name
        self.label = doc.Label
        self.staging = staging
        self.source = source
        self.signature = sig

    def doc(self):
        return App.listDocuments().get(self.name)

    def problem(self):
        doc = self.doc()
        if doc is None:
            return "its document was closed"
        if self.name in _spoiled:
            return "it could not be used"
        if signature(self.source) != self.signature:
            return "%s changed since it was copied" % os.path.basename(self.source)
        if not os.path.isfile(self.staging):
            return "its file is gone"
        try:
            import FreeCADGui as Gui
            gdoc = Gui.getDocument(doc.Name)
            if gdoc is not None and gdoc.Modified:
                return "it was changed"
        except Exception:
            pass
        return None


def ready():
    return [r for lst in _ready.values() for r in lst]


def is_prepared(doc):
    name = getattr(doc, "Name", doc)
    return any(r.name == name for r in ready())


def hidden_copy(doc):
    if not _ready and not _state["own"]:
        return False
    try:
        name = doc.FileName
    except Exception:
        return False
    if not name:
        return False
    prefix = _state.get("prefix")
    if prefix is None:
        prefix = _state["prefix"] = os.path.normcase(os.path.abspath(folder())) + os.sep
    return os.path.normcase(name).startswith(prefix)


def is_leaf(path):
    sig = signature(path)
    hit = _leaf.get(_norm(path))
    if hit is not None and hit[0] == sig:
        return hit[1]
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("Document.xml").decode("utf-8", "replace")
        leaf = _XLINK_FILE.search(xml) is None
    except Exception:
        leaf = False
    _leaf[_norm(path)] = (sig, leaf)
    return leaf


def wanted():
    from hybriddesign.ops import independent as naming
    counts, there = {}, {}
    for d in App.listDocuments().values():
        if is_prepared(d):
            continue
        for o in d.Objects:
            if o.TypeId not in LINK_TYPES:
                continue
            try:
                if int(getattr(o, "ElementCount", 0) or 0) > 1:
                    continue
                value = o.LinkedObject
                target = value[0] if isinstance(value, tuple) else value
            except Exception:
                continue
            if target is None or target.Document is d:
                continue
            path = target.Document.FileName
            if path not in there:
                there[path] = bool(path) and path.lower().endswith(".fcstd") and os.path.isfile(path)
            if not there[path]:
                continue
            key = _norm(path)
            _p, n, library = counts.get(key, (path, 0, False))
            if d.FileName and not library:
                library = not naming.inside(path, os.path.dirname(os.path.abspath(d.FileName)))
            counts[key] = (path, n + 1, library)
    out = {}
    for key, (path, n, library) in counts.items():
        if n < 2 and not library:
            continue
        sig = signature(path)
        if sig is None or sig[0] < MIN_BYTES or not is_leaf(path):
            continue
        out[key] = (path, min(n, per_file()))
    return out


def _tree_rows(labels):
    try:
        from hybriddesign.gui import reparent
        trees = reparent.tree_widgets()
    except Exception:
        return []
    out = []
    for tree in trees:
        for i in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(i)
            if item.text(0) in labels:
                out.append(item)
    return out


def hide_rows():
    labels = set(r.label for r in ready())
    if not labels:
        return 0
    n = 0
    for item in _tree_rows(labels):
        if not item.isHidden():
            item.setHidden(True)
            n += 1
    return n


def _show_row(label):
    for item in _tree_rows({label}):
        item.setHidden(False)


def drop(r, why):
    lst = _ready.get(_norm(r.source), [])
    if r in lst:
        lst.remove(r)
    if not lst:
        _ready.pop(_norm(r.source), None)
    doc = r.doc()
    if doc is not None:
        try:
            import FreeCADGui as Gui
            gdoc = Gui.getDocument(doc.Name)
            if gdoc is not None:
                gdoc.Modified = False
        except Exception:
            pass
        _state["own"] += 1
        try:
            App.closeDocument(doc.Name)
        finally:
            _state["own"] -= 1
    if os.path.isfile(r.staging):
        os.remove(r.staging)
    STATS["dropped"] += 1
    log("prepared copy of %s dropped: %s" % (os.path.basename(r.source), why))


def prepare(path):
    from hybriddesign import kernel_gate
    from hybriddesign.gui import doc_clone
    from hybriddesign.gui import independent as gind
    from hybriddesign.ops import independent as naming
    t = time.perf_counter()
    sig = signature(path)
    os.makedirs(folder(), exist_ok=True)
    _state["count"] += 1
    stem = os.path.splitext(os.path.basename(path))[0]
    label = "%s%s%d" % (stem, SUFFIX, _state["count"])
    staging = os.path.join(folder(), label + ".FCStd")
    shutil.copyfile(path, staging)
    try:
        naming.rewrite(staging, os.path.dirname(os.path.abspath(path)), None, label=label,
                       thumbnail=gind._thumbnail_of(path))
        active = _active()
        _state["own"] += 1
        try:
            with kernel_gate.operation():
                doc = doc_clone.open_restoring(_fwd(staging))
        finally:
            _state["own"] -= 1
        _restore_active(active)
    except Exception:
        if os.path.isfile(staging):
            os.remove(staging)
        raise
    r = Ready(doc, staging, path, sig)
    _ready.setdefault(_norm(path), []).append(r)
    hide_rows()
    STATS["prepared"] += 1
    STATS["prepare_ms"].append(round((time.perf_counter() - t) * 1000.0, 1))
    _took[_norm(path)] = (sig, STATS["prepare_ms"][-1])
    _state["ms_per_mb"] = STATS["prepare_ms"][-1] / max(sig[0] / 1e6, 0.1)
    log("prepared copy of %s (%.0f ms)" % (os.path.basename(path), STATS["prepare_ms"][-1]))
    return r


def _active():
    try:
        import FreeCADGui as Gui
        g = Gui.ActiveDocument
        return (App.ActiveDocument.Name if App.ActiveDocument else None, g.Document.Name if g is not None else None)
    except Exception:
        return (None, None)


def _restore_active(active):
    app_name, gui_name = active
    try:
        if app_name and app_name in App.listDocuments() and (App.ActiveDocument is None
                                                             or App.ActiveDocument.Name != app_name):
            App.setActiveDocument(app_name)
        import FreeCADGui as Gui
        if gui_name and gui_name in App.listDocuments():
            g = Gui.ActiveDocument
            if g is None or g.Document.Name != gui_name:
                Gui.ActiveDocument = Gui.getDocument(gui_name)
    except Exception as exc:
        log("prepared copies: the active document was not given back: %s" % exc)


def take(src, final):
    if not enabled() or not getattr(src, "FileName", ""):
        return None
    lst = _ready.get(_norm(src.FileName)) or []
    for r in list(lst):
        if r.name in _spoiled or r.problem() is not None:
            continue
        lst.remove(r)
        if not lst:
            _ready.pop(_norm(src.FileName), None)
        t = time.perf_counter()
        try:
            doc = _deliver(r, final)
        except Exception as exc:
            STATS["failed"] += 1
            log("prepared copy of %s not used (%s): copied as before" % (os.path.basename(r.source), exc))
            _ready.setdefault(_norm(r.source), []).insert(0, r)
            _spoiled.add(r.name)
            return None
        STATS["taken"] += 1
        STATS["take_ms"].append(round((time.perf_counter() - t) * 1000.0, 1))
        return doc
    return None


def _deliver(r, final):
    import FreeCADGui as Gui
    from hybriddesign.ops import independent as naming
    doc = r.doc()
    stem = os.path.splitext(os.path.basename(final))[0]
    naming.rewrite(r.staging, None, None, label=stem, uid=doc.Uid)
    try:
        os.replace(r.staging, final)
    except OSError:
        shutil.copyfile(r.staging, final)
        os.remove(r.staging)
    _show_row(r.label)
    try:
        doc.FileName = _fwd(final)
        doc.Label = stem
    except Exception:
        if os.path.isfile(final) and not os.path.isfile(r.staging):
            os.replace(final, r.staging)
        raise
    gdoc = Gui.getDocument(doc.Name)
    if gdoc is not None:
        gdoc.Modified = False
    log("Make Independent: %s is the prepared copy of %s" % (os.path.basename(final), os.path.basename(r.source)))
    return doc


def in_front():
    try:
        from PySide import QtWidgets
        app = QtWidgets.QApplication.instance()
        return app is not None and app.activeWindow() is not None
    except Exception:
        return False


def idle_needed():
    if in_front():
        return max(IDLE_S, App.ParamGet(PARAM).GetFloat("PreparedIdleS", ACTIVE_IDLE_S))
    return IDLE_S


def expected_ms(path):
    sig = signature(path)
    took = _took.get(_norm(path))
    if took is not None and took[0] == sig:
        return took[1]
    return (sig[0] if sig else 0) / 1e6 * _state["ms_per_mb"]


def _idle_s():
    if os.name == "nt":
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    from PySide import QtGui
    pos = QtGui.QCursor.pos()
    now = time.perf_counter()
    if _state["cursor"] != (pos.x(), pos.y()):
        _state["cursor"] = (pos.x(), pos.y())
        _state["cursor_at"] = now
    return now - _state["cursor_at"]


def busy():
    from hybriddesign import kernel_gate, main_thread
    if kernel_gate.busy():
        return "an operation or a recompute runs"
    if main_thread.restore_running() or App.isRestoring():
        return "a document is restored"
    try:
        from hybriddesign.gui import background, commands, render_hold
        if background.running():
            return "a job runs"
        if render_hold.active():
            return "the views are held"
        if commands.sketch_gate_waiting():
            return "Create Sketch waits for a click"
    except Exception:
        pass
    from PySide import QtWidgets
    app = QtWidgets.QApplication.instance()
    if app is not None and (app.activeModalWidget() is not None or app.activePopupWidget() is not None):
        return "a dialog is open"
    why = task_dialog()
    if why:
        return why
    try:
        import FreeCADGui as Gui
        g = Gui.ActiveDocument
        if g is not None and g.getInEdit() is not None:
            return "an object is in edit"
    except Exception:
        pass
    return ""


def task_dialog():
    try:
        from hybriddesign.gui.panels import base
        panel = base.active_panel()
        if panel is not None:
            return "the %s panel is open" % getattr(panel, "title", "HD")
    except Exception as exc:
        return "the HD panel cannot be read (%s)" % exc
    try:
        import FreeCADGui as Gui
        if Gui.Control.activeDialog():
            return "a task dialog is open"
        for name in list(App.listDocuments()):
            gdoc = Gui.getDocument(name)
            if gdoc is None:
                continue
            try:
                if Gui.Control.activeDialog(gdoc):
                    return "a task dialog is open in %s" % name
            except TypeError:
                break
    except Exception as exc:
        return "the task dialogs cannot be read (%s)" % exc
    return ""


def may_close():
    try:
        import FreeCADGui as Gui
        return not Gui.Selection.hasSelection()
    except Exception:
        return False


def step(force=False):
    hide_rows()
    if not force and (_idle_s() < idle_needed() or busy()):
        return ""
    if not enabled():
        had = ready()
        if had and not may_close():
            return "waiting"
        for r in had:
            drop(r, "prepared copies are switched off")
        return "off" if had else ""
    for r in ready():
        why = r.problem()
        if why is not None:
            if not may_close():
                return "waiting"
            drop(r, why)
            _spoiled.discard(r.name)
            return "dropped"
    from hybriddesign.gui import model_revision
    stamp = (model_revision.value(), in_front())
    if not force and _state["rested"][0] == stamp and time.monotonic() - _state["rested"][1] < REST_S:
        return ""
    want = wanted()
    for key, lst in list(_ready.items()):
        extra = len(lst) - want.get(key, (None, 0))[1]
        if extra > 0:
            if not may_close():
                return "waiting"
            drop(lst[-1], "no longer linked as often")
            return "dropped"
    todo = []
    for key, (path, n) in want.items():
        if len(_ready.get(key, [])) < n:
            todo.append((signature(path)[0], path))
    if not force and in_front():
        todo = [row for row in todo if expected_ms(row[1]) <= FRONT_MS]
    if not todo:
        _state["rested"] = (stamp, time.monotonic())
        return ""
    todo.sort(reverse=True)
    path = todo[0][1]
    try:
        from hybriddesign.gui import stall_watch
        with stall_watch.doing("prepared copy " + os.path.basename(path)):
            prepare(path)
    except Exception as exc:
        STATS["failed"] += 1
        _leaf[_norm(path)] = (signature(path), False)
        log("prepared copy of %s not made: %s" % (os.path.basename(path), exc))
        return "failed"
    return "prepared"


def _tick():
    try:
        step()
    except Exception as exc:
        log("prepared copies: %s" % exc)


class _GuiObserver(object):
    def slotActivateDocument(self, gdoc):
        if _ready:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, hide_rows)


class _AppObserver(object):
    def slotDeletedDocument(self, doc):
        for r in ready():
            if r.name == doc.Name:
                lst = _ready.get(_norm(r.source), [])
                if r in lst:
                    lst.remove(r)
                if not lst:
                    _ready.pop(_norm(r.source), None)
                if os.path.isfile(r.staging):
                    try:
                        os.remove(r.staging)
                    except OSError:
                        pass


def install():
    if _state["timer"] is not None or not App.GuiUp:
        return
    from PySide import QtCore
    from hybriddesign import main_thread
    gui_obs, app_obs = _GuiObserver(), _AppObserver()
    main_thread.add_gui_observer(gui_obs)
    main_thread.add_app_observer(app_obs)
    _state["observer"] = (gui_obs, app_obs)
    timer = QtCore.QTimer()
    timer.timeout.connect(_tick)
    timer.start(TICK_MS)
    _state["timer"] = timer
    _clear_old_folders()


def _clear_old_folders():
    base = os.path.dirname(folder())
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        if name == str(os.getpid()) or not name.isdigit():
            continue
        path = os.path.join(base, name)
        if _process_alive(int(name)):
            continue
        shutil.rmtree(path, ignore_errors=True)


def _process_alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return bool(ok) and code.value == 259
