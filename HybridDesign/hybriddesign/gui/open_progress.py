# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A progress window while FreeCAD opens an FCStd or imports a STEP / IGES file (preference Mod/HybridDesign/OpenProgressWindow)."""
from hybriddesign.gui.provider_object import provider_object
import json
import os
import subprocess
import sys
import time
import zipfile

import FreeCAD as App
from hybriddesign import main_thread

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "OpenProgressWindow"
SHOW_AFTER = 1.0
TIMEOUT = 1800.0
QUIET_END = 0.5
TICK_MS = 50
LOG_ENV = "HD_OPEN_PROGRESS_LOG"
GRAB_ENV = "HD_OPEN_PROGRESS_GRABS"
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "progress_window.py")
ITEM_AFTER = 1.0
LONG_ITEM = 5.0
_TR = "HybridDesign"

_session = [None]
_last = [None]
_fresh = {}
_watcher = [None]
_tr_cache = {}


def _log(text):
    App.Console.PrintLog("[HD] open progress: %s\n" % text)


def tr(text):
    done = _tr_cache.get(text)
    if done is not None:
        return done
    try:
        from PySide import QtCore
        done = QtCore.QCoreApplication.translate(_TR, text)
    except Exception:
        done = text
    _tr_cache[text] = done
    return done


GENERIC_TYPES = ("Feature", "FeaturePython", "Part", "DocumentObjectGroup", "Origin")


def item_title(label, type_id=None, parent=None):
    label = label or "?"
    short = (type_id or "").rsplit("::", 1)[-1]
    text = label
    if short and len(short) <= 14 and short not in GENERIC_TYPES and short.lower() not in label.lower():
        text = "%s (%s)" % (label, short)
    if parent:
        text = "%s / %s" % (parent, text)
    return text


def object_title(obj):
    try:
        label, type_id = obj.Label, obj.TypeId
    except Exception:
        return "?"
    parent = None
    try:
        group = obj.getParentGeoFeatureGroup()
        if group is not None:
            parent = group.Label
    except Exception:
        pass
    return item_title(label, type_id, parent)


def recompute_text(i, n, item):
    return tr("Recomputing {i} of {n}: {item}").format(i=i, n=n, item=item)


def enabled():
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))


def active():
    return _session[0]


def last_session():
    return _last[0]


def helper_python():
    homes = []
    try:
        homes.append(os.path.join(App.getHomePath(), "bin"))
    except Exception:
        pass
    homes.append(os.path.dirname(sys.executable))
    for home in homes:
        for name in ("pythonw.exe", "python.exe") if sys.platform == "win32" else ("python3", "python"):
            path = os.path.join(home, name)
            if os.path.isfile(path):
                return path
    return sys.executable


def fcstd_counts(path):
    import re
    counts = []
    try:
        with zipfile.ZipFile(path) as z:
            for member, pattern in (("Document.xml", r'<Objects Count="(\d+)"'),
                                    ("GuiDocument.xml", r'<ViewProviderData Count="(\d+)"')):
                try:
                    with z.open(member) as f:
                        m = re.search(pattern, f.read(65536).decode("utf-8", "replace"))
                    counts.append(int(m.group(1)) if m else None)
                except KeyError:
                    counts.append(None)
    except Exception:
        return None, None
    return counts[0], counts[1]


class _Pipe(object):
    def __init__(self):
        self.fd = None
        self.dropped = 0
        self.written = 0

    def spawn(self, argv, stderr_path=None):
        if sys.platform == "win32":
            import _winapi
            import msvcrt
            read_h, write_h = _winapi.CreatePipe(None, 1 << 16)
            read_fd = msvcrt.open_osfhandle(read_h, os.O_RDONLY)
            self.fd = msvcrt.open_osfhandle(write_h, 0)
            try:
                import ctypes
                from ctypes import wintypes
                mode = wintypes.DWORD(0x1)
                ctypes.windll.kernel32.SetNamedPipeHandleState(wintypes.HANDLE(write_h), ctypes.byref(mode), None, None)
            except Exception as exc:
                _log("the pipe stays blocking: %s" % exc)
        else:
            read_fd, self.fd = os.pipe()
            os.set_blocking(self.fd, False)
        err = open(stderr_path, "ab") if stderr_path else subprocess.DEVNULL
        try:
            proc = subprocess.Popen(argv, stdin=read_fd, stdout=subprocess.DEVNULL, stderr=err, close_fds=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            os.close(read_fd)
            if err is not subprocess.DEVNULL:
                err.close()
        return proc

    def write(self, obj):
        if self.fd is None:
            return False
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            n = os.write(self.fd, data)
        except OSError:
            self.dropped += 1
            return False
        if n < len(data):
            try:
                os.write(self.fd, b"\n")
            except OSError:
                pass
            self.dropped += 1
            return False
        self.written += 1
        return True

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


class Session(object):
    def __init__(self, kind, path, doc_name=None):
        self.kind = kind
        self.path = path
        self.doc_name = doc_name
        self.t0 = time.time()
        self.perf0 = time.perf_counter()
        self.pipe = _Pipe()
        self.proc = None
        self.stages = []
        self.sent = 0
        self.last_send = 0.0
        self.last_text = None
        self.finished = False
        self.end_reason = None
        self.ended_at = None
        self.hook_seconds = 0.0
        self.activity = 0
        self.observers = []
        self.timer = None
        self.quiet = 0.0
        self.last_tick = None
        self.last_activity = -1
        self.seen_objects = set()
        self.passed = {}
        self.seen_objects_visible = set()
        self.seen_views = set()
        self.n_objects = None
        self.n_views = None
        self.phase = "start"
        self.imported = 0
        self.held = False
        self.item_key = None
        self.item_text = None
        self.item_t0 = None
        self.recompute = _RecomputeWatch(self)
        _tr_cache.clear()

    def start(self, text):
        title = (tr("Opening {file}") if self.kind == "open" else tr("Importing {file}")).format(
            file=os.path.basename(self.path or ""))
        cfg = {"pid": os.getpid(), "t0": self.t0, "show_after": SHOW_AFTER, "timeout": TIMEOUT, "title": title,
               "text": text, "elapsed": tr("{s} s"), "elapsed_long": tr("{m}:{ss:02d}"), "hwnd": 0, "geometry": None,
               "item_after": ITEM_AFTER, "long_after": LONG_ITEM}
        try:
            import FreeCADGui as Gui
            mw = Gui.getMainWindow()
            g = mw.frameGeometry()
            cfg["geometry"] = [g.x(), g.y(), g.width(), g.height()]
            cfg["hwnd"] = int(mw.winId())
        except Exception as exc:
            _log("main window geometry unknown: %s" % exc)
        log_path = os.environ.get(LOG_ENV)
        if log_path:
            cfg["log"] = log_path
            if os.environ.get(GRAB_ENV):
                cfg["grab_dir"] = os.environ[GRAB_ENV]
        t = time.perf_counter()
        try:
            self.proc = self.pipe.spawn([helper_python(), HELPER, json.dumps(cfg)],
                                        stderr_path=(log_path + ".stderr") if log_path else None)
        except Exception as exc:
            _log("the progress window could not start: %s" % exc)
            self.proc = None
        self.spawn_seconds = time.perf_counter() - t
        self.stage("start", text, force=True)

    def stage(self, code, text, i=None, n=None, force=False, throttle=0.0, item_t0=None):
        now = time.perf_counter()
        if item_t0 is None:
            self.item_key = self.item_text = None
        self.stages.append((round(now - self.perf0, 4), code, text, i, n))
        if self.proc is None:
            return
        if not force and throttle and now - self.last_send < throttle and (i is None or n is None or i < n):
            return
        msg = {"stage": code, "text": text, "i": i, "n": n}
        if item_t0 is not None:
            msg["item_t0"] = item_t0
        if self.pipe.write(msg):
            self.sent += 1
            try:
                from hybriddesign.gui import responsiveness
                responsiveness.progress(text)
            except Exception:
                pass
        self.last_send = now
        self.last_text = text

    def item(self, code, key, text, i=None, n=None, t0=None):
        if key == self.item_key and text == self.item_text:
            return False
        if key != self.item_key or t0 is not None:
            self.item_t0 = time.time() if t0 is None else t0
        self.stage(code, text, i, n, force=True, item_t0=self.item_t0)
        self.item_key = key
        self.item_text = text
        return True

    def end(self, reason):
        if self.end_reason is not None:
            return
        self.end_reason = reason
        self.ended_at = round(time.perf_counter() - self.perf0, 4)
        self.stages.append((self.ended_at, "done", reason, None, None))
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
        self.remove_observers()
        self.passed = {}
        self.pipe.write({"done": True})
        self.pipe.close()
        if _session[0] is self:
            _session[0] = None
        _log("%s %s ended (%s) after %.2f s, %d stage(s) sent, %.3f s in hooks"
             % (self.kind, os.path.basename(self.path or ""), reason, self.ended_at, self.sent, self.hook_seconds))

    def add_observers(self, app_observer, gui_observer=None):
        import FreeCADGui as Gui
        main_thread.add_app_observer(app_observer)
        self.observers.append(("app", app_observer))
        if gui_observer is not None:
            main_thread.add_gui_observer(gui_observer)
            self.observers.append(("gui", gui_observer))

    def remove_observers(self):
        for kind, obs in self.observers:
            try:
                if kind == "app":
                    main_thread.remove_app_observer(obs)
                else:
                    import FreeCADGui as Gui
                    main_thread.remove_gui_observer(obs)
            except Exception as exc:
                _log("observer not removed: %s" % exc)
        self.observers = []

    def start_end_timer(self):
        from PySide import QtCore
        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self._tick)
        self.last_tick = time.perf_counter()
        self.timer.start(TICK_MS)

    def _tick(self):
        now = time.perf_counter()
        gap = now - self.last_tick
        self.last_tick = now
        if self.held:
            self.quiet = 0.0
            self.last_activity = self.activity
            return
        if self.finished:
            self.end("opened")
            return
        if gap < 3 * TICK_MS / 1000.0 and self.activity == self.last_activity:
            self.quiet += gap
            if self.quiet >= QUIET_END:
                self.end("idle")
        else:
            self.quiet = 0.0
        self.last_activity = self.activity


def _timed(fn):
    def wrapper(self, *args):
        session = self.session
        if session.end_reason is not None:
            return
        t = time.perf_counter()
        session.activity += 1
        try:
            fn(self, *args)
        except Exception as exc:
            _log("hook %s failed: %s" % (fn.__name__, exc))
        finally:
            session.hook_seconds += time.perf_counter() - t
    wrapper.__name__ = fn.__name__
    return wrapper


def _doc_name(obj):
    try:
        return obj.Document.Name
    except Exception:
        return None


def _will_recompute(obj):
    return "Touched" in obj.State or obj.MustExecute


def _acyclic(objs):
    index = {}
    for k, o in enumerate(objs):
        index[o.FullName] = k
    waiting = [0] * len(objs)
    users = [[] for _ in objs]
    for k, o in enumerate(objs):
        deps = set()
        for d in o.OutList:
            j = index.get(d.FullName)
            if j is not None:
                deps.add(j)
        waiting[k] = len(deps)
        for j in deps:
            users[j].append(k)
    ready = [k for k, w in enumerate(waiting) if w == 0]
    seen = 0
    while ready:
        j = ready.pop()
        seen += 1
        for k in users[j]:
            waiting[k] -= 1
            if waiting[k] == 0:
                ready.append(k)
    return seen == len(objs)


def recompute_plan(doc):
    objs = doc.Objects
    if not any(_will_recompute(o) for o in objs):
        return []
    if not _acyclic(App.getDependentObjects(objs, 0)):
        return None
    plan = []
    marked = set()
    for o in App.getDependentObjects(objs, 1):
        key = o.FullName
        if key in marked or _will_recompute(o):
            plan.append((key, o))
            for user in o.InList:
                marked.add(user.FullName)
    return plan


class _RecomputeWatch(object):
    def __init__(self, session):
        self.session = session
        self.running = False
        self.doc_name = None
        self.nested = 0
        self.known = True
        self.keys = []
        self.objs = []
        self.pos = {}
        self.done = set()
        self.current = 0
        self.count = 0
        self.slot_t0 = None
        self.phase_before = None
        self.plan_seconds = 0.0
        self.recomputes = 0

    def begin(self, doc, announce=True):
        if self.running:
            if doc.Name != self.doc_name:
                self.nested += 1
            return
        imports = sys.modules.get("hybriddesign.ops.imports")
        if imports is not None and imports.converting:
            return
        s = self.session
        t = time.perf_counter()
        try:
            plan = recompute_plan(doc)
        except Exception as exc:
            _log("recompute plan unknown: %s" % exc)
            plan = None
        self.plan_seconds += time.perf_counter() - t
        self.recomputes += 1
        self.known = plan is not None
        plan = plan or []
        self.keys = [k for k, _o in plan]
        self.objs = [o for _k, o in plan]
        self.pos = dict((k, j) for j, k in enumerate(self.keys))
        self.done = set()
        self.current = 0
        self.count = 0
        self.running = True
        self.doc_name = doc.Name
        self.nested = 0
        self.phase_before = s.phase
        s.phase = "recompute"
        self.slot_t0 = time.time()
        if announce:
            self.show()

    def show(self):
        s = self.session
        while self.current < len(self.keys) and self.keys[self.current] in self.done:
            self.current += 1
        if not self.known:
            s.item("recompute", ("#", self.count), tr("Recomputing"), t0=self.slot_t0)
            return
        if self.current < len(self.keys):
            i, n = self.current + 1, len(self.keys)
            key = self.keys[self.current]
            s.item("recompute", key, recompute_text(i, n, object_title(self.objs[self.current])), i, n, t0=self.slot_t0)
        else:
            s.item("recompute", ("#", self.count), tr("Recomputing"), t0=self.slot_t0)

    def recomputed(self, obj, doc_name=None):
        if not self.running:
            try:
                doc = obj.Document
                if not doc.Recomputing or (doc_name is not None and doc.Name != doc_name):
                    return
            except Exception:
                return
            self.begin(doc, announce=False)
            if not self.running:
                return
        key = obj.FullName
        j = self.pos.get(key)
        if j is None and self.nested:
            return
        self.count += 1
        self.slot_t0 = time.time()
        if j is not None:
            self.done.add(key)
            if j >= self.current:
                self.current = j + 1
        self.show()

    def shape_set(self, obj):
        j = self.pos.get(obj.FullName)
        if j is not None and j > self.current and self.keys[j] not in self.done:
            self.current = j
            self.show()

    def end(self, doc):
        if not self.running:
            return
        if doc.Name != self.doc_name:
            self.nested = max(0, self.nested - 1)
            return
        s = self.session
        self.running = False
        s.phase = self.phase_before
        s.stage("recompute", tr("Recomputed: {k} object(s)").format(k=self.count), force=True)
        self.keys, self.objs, self.pos, self.done = [], [], {}, set()


class _OpenApp(object):
    def __init__(self, session):
        self.session = session

    @_timed
    def slotBeforeChangeObject(self, obj, prop):
        s = self.session
        if s.recompute.running:
            if prop == "Shape":
                s.recompute.shape_set(obj)
            return
        if s.phase not in ("start", "read"):
            return

        if s.passed.get(id(obj)) is obj:
            return
        if _doc_name(obj) != s.doc_name:
            s.passed[id(obj)] = obj
            return
        name = obj.Name
        s.passed[id(obj)] = obj
        if name in s.seen_objects:
            return
        s.seen_objects.add(name)
        s.phase = "read"
        k = len(s.seen_objects)
        n = max(s.n_objects or 0, k)
        s.stage("read", tr("Reading objects {i}/{n}").format(i=k, n=n), k, n, throttle=0.1)

    @_timed
    def slotBeforeRecomputeDocument(self, doc):
        if doc.Name == self.session.doc_name or self.session.recompute.running:
            self.session.recompute.begin(doc)

    @_timed
    def slotRecomputedObject(self, obj):
        self.session.recompute.recomputed(obj, self.session.doc_name)

    @_timed
    def slotRecomputedDocument(self, doc):
        self.session.recompute.end(doc)

    @_timed
    def slotActivateDocument(self, doc):
        s = self.session
        if doc.Name == s.doc_name and s.phase != "start":
            if not s.finished:
                s.finished = True
                s.stage("finish", tr("Finishing"), force=True)

    @_timed
    def slotDeletedDocument(self, doc):
        if doc.Name == self.session.doc_name:
            self.session.end("document closed")


class _OpenGui(object):
    HD_PROPS = {"slotBeforeChangeObject": ("OnTopWhenSelected", "Visibility")}

    def __init__(self, session):
        self.session = session

    @_timed
    def slotBeforeChangeObject(self, vp, prop):
        if prop == "OnTopWhenSelected":
            obj = provider_object(vp)
            if obj is None:
                return
            self.session.seen_objects_visible.add(obj.Name)
            return
        if prop != "Visibility":
            return
        s = self.session
        obj = provider_object(vp)
        if obj is None:
            return
        name = obj.Name
        if name not in s.seen_objects_visible or name in s.seen_views or _doc_name(obj) != s.doc_name:
            return
        s.phase = "display"
        s.seen_views.add(name)
        k = len(s.seen_views)
        n = max(s.n_views or 0, k)

        s.item("display", name, tr("Building display {i}/{n}: {label}").format(i=k, n=n, label=obj.Label), k, n)


def hold_for_refinement(doc_name, total):
    session = _session[0]
    if session is None or session.kind != "open" or session.doc_name != doc_name or total <= 0:
        return False
    session.held = True
    session.finished = False
    session.stage("refine", tr("Refining display 0/{n}").format(n=total), 0, total, force=True)
    return True


def refinement_progress(doc_name, done, total, label=""):
    session = _session[0]
    if session is None or not session.held or session.doc_name != doc_name:
        return False
    session.activity += 1
    text = (tr("Refining display {i}/{n}: {label}").format(i=done, n=total, label=label) if label
            else tr("Refining display {i}/{n}").format(i=done, n=total))
    session.stage("refine", text, done, total, force=False, throttle=0.1)
    return True


def release(doc_name, reason="refined"):
    session = _session[0]
    if session is None or session.doc_name != doc_name:
        return False
    session.held = False
    session.finished = True
    session.end(reason)
    return True


def begin_open(doc, path):
    if _session[0] is not None or not enabled():
        return None
    try:
        from hybriddesign import kernel_gate
        if kernel_gate.in_operation():
            _log("open of %s inside an operation: no window" % path)
            return None
    except Exception:
        pass
    t = time.perf_counter()
    session = Session("open", path, doc.Name)
    session.n_objects, session.n_views = fcstd_counts(path)
    _session[0] = session
    _last[0] = session
    session.start(tr("Reading objects {i}/{n}").format(i=0, n=session.n_objects or "?"))
    session.add_observers(_OpenApp(session), _OpenGui(session))
    session.start_end_timer()
    session.hook_seconds += time.perf_counter() - t
    return session


class _Watcher(object):
    def slotCreatedDocument(self, doc):
        try:
            _fresh[doc.Name] = True
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, lambda name=doc.Name: _fresh.pop(name, None))
        except Exception as exc:
            _log("watcher: %s" % exc)

    def slotChangedDocument(self, doc, prop):
        if prop != "FileName":
            return
        try:
            if not _fresh.pop(doc.Name, None):
                return
            path = doc.FileName
            if not path or not path.lower().endswith(".fcstd") or doc.Objects:
                return
            begin_open(doc, path)
        except Exception as exc:
            _log("watcher: %s" % exc)


def install():
    if _watcher[0] is not None:
        return True
    if not App.GuiUp:
        return False
    watcher = _Watcher()
    main_thread.add_app_observer(watcher)
    _watcher[0] = watcher
    _log("watching opens")
    return True


def uninstall():
    if _watcher[0] is not None:
        try:
            main_thread.remove_app_observer(_watcher[0])
        except Exception:
            pass
        _watcher[0] = None


def installed():
    return _watcher[0] is not None


class _ImportApp(object):
    HD_PROPS = {"slotBeforeChangeObject": ("Shape",)}

    def __init__(self, session):
        self.session = session

    @_timed
    def slotCreatedObject(self, obj):
        s = self.session
        s.imported += 1
        if s.phase in ("start", "read"):
            s.phase = "read"
            s.stage("import", tr("Reading {file}: {k} object(s)").format(file=os.path.basename(s.path), k=s.imported),
                    throttle=0.1)

    @_timed
    def slotBeforeChangeObject(self, obj, prop):
        if prop != "Shape":
            return
        s = self.session
        if s.recompute.running:
            s.recompute.shape_set(obj)
            return
        if s.phase not in ("start", "read"):
            return
        try:
            view = obj.ViewObject
            if view is None or not obj.Visibility:
                return
        except Exception:
            return
        s.item("display", obj.FullName, tr("Building display: {label}").format(label=object_title(obj)))

    @_timed
    def slotBeforeRecomputeDocument(self, doc):
        self.session.recompute.begin(doc)

    @_timed
    def slotRecomputedObject(self, obj):
        self.session.recompute.recomputed(obj)

    @_timed
    def slotRecomputedDocument(self, doc):
        self.session.recompute.end(doc)


class _ImportGui(object):
    def __init__(self, session, quality):
        self.session = session
        self.quality = quality
        self.applied = []

    @_timed
    def slotCreatedObject(self, vp):
        if self.quality is None:
            return
        obj = provider_object(vp)
        if obj is None:
            return
        props = vp.PropertiesList
        if "AngularDeflection" not in props or "Deviation" not in props:
            return
        angle, deviation = self.quality
        vp.Deviation = deviation
        vp.AngularDeflection = angle
        self.applied.append(obj.Name)


class import_session(object):
    def __init__(self, path, quality=None):
        self.path = path
        self.quality = quality
        self.session = None
        self.gui = None
        self.listening = False

    def __enter__(self):
        self.gui = None
        want_window = enabled() and App.GuiUp and _session[0] is None
        if not want_window and self.quality is None:
            return self
        if not App.GuiUp:
            return self
        session = Session("import", self.path)
        self.session = session
        _last[0] = session
        if want_window:
            _session[0] = session
            session.start(tr("Reading {file}").format(file=os.path.basename(self.path)))
            app_obs = _ImportApp(session)
        else:
            app_obs = None
        self.gui = _ImportGui(session, self.quality)
        session.applied = self.gui.applied
        if app_obs is not None:
            session.add_observers(app_obs, self.gui)
            self._listen(True)
        else:
            import FreeCADGui as Gui
            main_thread.add_gui_observer(self.gui)
            session.observers.append(("gui", self.gui))
        return self

    def stage(self, code, text):
        if self.session is not None and self.session.proc is not None:
            self.session.phase = code
            self.session.stage(code, text, force=True)

    def _listen(self, on):
        try:
            from hybriddesign.ops import imports
            if on and not self.listening:
                imports.feature_listeners.append(self._feature)
                self.listening = True
            elif not on and self.listening:
                self.listening = False
                imports.feature_listeners.remove(self._feature)
        except Exception as exc:
            _log("imported features are not named on the window: %s" % exc)

    def _feature(self, index, total, feat):
        s = self.session
        if s is None or s.end_reason is not None:
            return
        t = time.perf_counter()
        s.activity += 1
        s.phase = "convert"
        s.item("convert", feat.FullName, tr("Turning into bodies {i} of {n}: {item}").format(
            i=index, n=total, item=object_title(feat)), index, total)
        s.hook_seconds += time.perf_counter() - t

    def __exit__(self, *exc):
        self._listen(False)
        if self.session is not None:
            self.session.end("imported" if exc[0] is None else "import failed")
        return False
