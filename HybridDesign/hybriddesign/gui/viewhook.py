# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One place for the things the viewport features share: the widget that gets the mouse, the visible-scene box they size themselves from, and the watcher that puts them on a view that appears later."""
import math
import FreeCAD as App
from hybriddesign import main_thread

EMPTY_DIAGONAL = 100.0
MIN_DIAGONAL = 1.0


def _gui():
    import FreeCADGui as Gui
    return Gui


def gui_documents():
    Gui = _gui()
    out = []
    for name in list(App.listDocuments()):
        try:
            gdoc = Gui.getDocument(name)
        except NameError:
            continue
        if gdoc is not None:
            out.append((name, gdoc))
    return out


def views(document_names=None):
    Gui = _gui()
    out = []
    for name in list(App.listDocuments()) if document_names is None else document_names:
        try:
            gdoc = Gui.getDocument(name)
            found = gdoc.mdiViewsOfType("Gui::View3DInventor") if gdoc is not None else []
        except Exception:
            continue
        for view in found:
            out.append((name, view))
    return out


def active_view():
    try:
        Gui = _gui()
        view = Gui.ActiveDocument.ActiveView if Gui.ActiveDocument is not None else None
    except Exception:
        return None
    return view if hasattr(view, "graphicsView") else None


def graphics_view(view):
    return view.graphicsView()


def forget_on_destroy(owner, widget, attr="widget"):
    if owner is None or widget is None:
        return False
    import weakref
    try:
        ref = weakref.ref(owner)

        wref = weakref.ref(widget)
    except TypeError:
        return False

    def gone(*_args):
        holder, held = ref(), wref()
        if holder is not None and held is not None and getattr(holder, attr, None) is held:
            setattr(holder, attr, None)

    try:
        widget.destroyed.connect(gone)
    except Exception as exc:
        App.Console.PrintLog("[HD] viewhook: the end of a view's widget is not watched (%s: %s)\n"
                             % (type(exc).__name__, exc))
        return False
    return True


STALE_RETRY_MS = 150
STALE_RETRIES = 40
_stale = {}
_watched = {}
_stale_seen = [False]
_stale_retries = [0]


class StaleWidget(RuntimeError):
    pass


def _shiboken():
    try:
        import shiboken6 as shiboken
    except ImportError:
        try:
            import shiboken2 as shiboken
        except ImportError:
            return None
    return shiboken


def _shiboken_valid(widget):
    shiboken = _shiboken()
    if shiboken is None:
        return True
    try:
        return bool(shiboken.isValid(widget))
    except Exception:
        return True


def _watch(widget):
    import weakref
    ident = id(widget)
    if ident in _watched:
        return
    try:
        _watched[ident] = weakref.ref(widget, lambda _ref, i=ident: (_watched.pop(i, None), _stale.pop(i, None)))
    except TypeError:
        return

    def died(*_args):
        ref = _watched.get(ident)
        wrapper = ref() if ref is not None else None
        if wrapper is None:
            return
        _stale[ident] = ref
        shiboken = _shiboken()
        if shiboken is not None:
            try:
                shiboken.invalidate(wrapper)
            except Exception as exc:
                App.Console.PrintLog("[HD] viewhook: a closed view's wrapper not invalidated (%s)\n" % exc)

    try:
        widget.destroyed.connect(died)
    except Exception:
        _watched.pop(ident, None)


def is_stale(widget):
    ref = _stale.get(id(widget))
    return (ref is not None and ref() is widget) or not _shiboken_valid(widget)


def live_graphics_view(view):
    widget = graphics_view(view)
    if is_stale(widget):
        shiboken = _shiboken()
        if shiboken is not None:
            try:
                shiboken.invalidate(widget)
            except Exception:
                pass
        del widget
        widget = graphics_view(view)
    if is_stale(widget):
        _stale_seen[0] = True
        raise StaleWidget("the wrapper PySide hands out for this view belongs to a closed view; retried in %d ms"
                          % STALE_RETRY_MS)
    _watch(widget)
    return widget


def _quiet_detach(hook):
    try:
        hook.detach()
    except Exception:
        pass


def attach_views(instances, make, label):
    attached, live = 0, set()
    for doc_name, view in views():
        try:
            widget = live_graphics_view(view)
        except StaleWidget as exc:
            if _stale_retries[0] == 0:
                App.Console.PrintLog("[HD] %s: a view waits for its current widget (%s)\n" % (label, exc))
            continue
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: a view without a widget (%s)\n" % (label, exc))
            continue
        identity = key(widget)
        live.add(identity)
        old = instances.get(identity)
        if old is not None:
            if getattr(old, "widget", None) is widget:
                continue
            _quiet_detach(instances.pop(identity))
        hook = None
        try:
            hook = make(doc_name, view, widget)
            instances[identity] = hook.attach()
        except Exception as exc:
            if hook is not None:
                _quiet_detach(hook)
            App.Console.PrintLog("[HD] %s: not attached to a view (%s)\n" % (label, exc))
            continue
        attached += 1
    for identity in [k for k in instances if k not in live]:
        _quiet_detach(instances.pop(identity))
    return attached


def key(widget):
    try:
        from PySide import QtCore
        return int(QtCore.QObject.__hash__(widget))
    except Exception:
        return id(widget)


class InvalidSceneBounds(ValueError):
    pass


GEOMETRY_PROPERTIES = ('Shape', 'Mesh', 'Points')


def model_geometry(obj):
    names = obj.PropertiesList
    for prop in GEOMETRY_PROPERTIES:
        if prop not in names:
            continue
        value = getattr(obj, prop, None)
        if value is not None and hasattr(value, 'BoundBox'):
            return value
    return None


def _visible_model_diagonal(view):
    identity = key(graphics_view(view))
    names = [name for name, candidate in views()
             if key(graphics_view(candidate)) == identity]
    low, high = [math.inf] * 3, [-math.inf] * 3
    for name in names:
        for obj in App.getDocument(name).Objects:
            provider = obj.ViewObject
            if provider is None or not provider.Visibility:
                continue
            geometry = model_geometry(obj)
            if geometry is None:
                continue
            bbox = geometry.BoundBox
            if not bbox.isValid():
                continue
            values = (bbox.XMin, bbox.YMin, bbox.ZMin, bbox.XMax, bbox.YMax, bbox.ZMax)
            if not all(math.isfinite(x) for x in values):
                raise InvalidSceneBounds('non-finite model bounds: %s.%s' % (name, obj.Name))
            for i in range(3):
                low[i], high[i] = min(low[i], values[i]), max(high[i], values[i + 3])
    if math.isinf(low[0]):
        return EMPTY_DIAGONAL
    return max(math.hypot(*(high[i] - low[i] for i in range(3))), MIN_DIAGONAL)


def _bounds_source(root, viewport, maximum):
    from pivy import coin
    def offending(node):
        action = coin.SoGetBoundingBoxAction(viewport)
        action.apply(node)
        box = action.getBoundingBox()
        if box.isEmpty():
            return False
        low, high = box.getMin().getValue(), box.getMax().getValue()
        return (not all(math.isfinite(x) for x in (*low, *high))
                or math.hypot(*(high[i] - low[i] for i in range(3))) > maximum)
    node = root
    while hasattr(node, 'getNumChildren'):
        child = next((node.getChild(i) for i in range(node.getNumChildren())
                      if offending(node.getChild(i))), None)
        if child is None:
            break
        node = child
    return str(node.getName()) or str(node.getTypeId().getName())


def scene_box(view, reject_invalid=False):
    try:
        from pivy import coin
        viewport = view.getViewer().getSoRenderManager().getViewportRegion()
        action = coin.SoGetBoundingBoxAction(viewport)
        root = view.getSceneGraph()
        action.apply(root)
        box = action.getBoundingBox()
        if box.isEmpty():
            return None
        low, high = box.getMin().getValue(), box.getMax().getValue()
        maximum = 1e6 * _visible_model_diagonal(view)
        if (not all(math.isfinite(x) for x in (*low, *high))
                or math.hypot(*(high[i] - low[i] for i in range(3))) > maximum):
            raise InvalidSceneBounds('invalid scene bounds from %s (limit %.9g mm)'
                                     % (_bounds_source(root, viewport, maximum), maximum))
    except Exception as exc:
        App.Console.PrintWarning('[HD] scene bounds rejected: %s; camera unchanged.\n' % exc)
        if reject_invalid:
            raise InvalidSceneBounds(str(exc)) from exc
        return None
    if any(high[i] < low[i] for i in range(3)):
        return None
    if all(abs(high[i] - low[i]) < 1e-12 for i in range(3)):
        return None
    return tuple(float(x) for x in low), tuple(float(x) for x in high)


def box_diagonal(box):
    return box_diagonals(box)[0]


def box_diagonals(box):
    if box is None:
        return EMPTY_DIAGONAL, EMPTY_DIAGONAL
    low, high = box
    diagonal = max(1e-9, sum((high[i] - low[i]) ** 2 for i in range(3)) ** 0.5)
    return (EMPTY_DIAGONAL if diagonal < MIN_DIAGONAL else diagonal), diagonal


def box_centre(box):
    if box is None:
        return (0.0, 0.0, 0.0)
    low, high = box
    return tuple((low[i] + high[i]) / 2.0 for i in range(3))


def scene_metrics(view):
    outer, _inner, centre = scene_metrics_full(view)
    return outer, centre


def scene_metrics_full(view, reject_invalid=False):
    box = scene_box(view, reject_invalid=reject_invalid)
    outer, inner = box_diagonals(box)
    return outer, inner, box_centre(box)


_callbacks = {}
_observer = None
_mdi = None
_pending = False


def _later(callback, delay=0):
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(delay, callback)
    except Exception:
        callback()


def _fire():
    global _pending
    _pending = False
    _stale_seen[0] = False
    for name, callback in list(_callbacks.items()):
        try:
            callback()
        except Exception as exc:
            App.Console.PrintLog("[HD] viewhook: %s could not attach (%s)\n" % (name, exc))

    if _stale_seen[0] and _stale_retries[0] < STALE_RETRIES:
        _stale_retries[0] += 1
        refresh(STALE_RETRY_MS)
    elif not _stale_seen[0]:
        _stale_retries[0] = 0


def refresh(delay=0):
    global _pending
    if _pending:
        return
    _pending = True
    _later(_fire, delay)


class _AppObserver(object):
    def slotCreatedDocument(self, doc):
        refresh(0)

    def slotDeletedDocument(self, doc):
        refresh(0)


def _mdi_area():
    try:
        from PySide import QtWidgets
        return _gui().getMainWindow().findChild(QtWidgets.QMdiArea)
    except Exception:
        return None


def _on_subwindow(*_args):
    refresh(0)


def register(name, attach_all):
    global _observer, _mdi
    _callbacks[name] = attach_all
    if _observer is None:
        _observer = _AppObserver()
        try:
            main_thread.add_app_observer(_observer)
        except Exception as exc:
            _observer = None
            App.Console.PrintLog("[HD] viewhook: no document observer (%s)\n" % exc)
    if _mdi is None:
        area = _mdi_area()
        if area is not None:
            try:
                area.subWindowActivated.connect(_on_subwindow)
                _mdi = area
            except Exception:
                _mdi = None
    return True


def unregister(name):
    global _observer, _mdi
    _callbacks.pop(name, None)
    if _callbacks:
        return False
    if _observer is not None:
        try:
            main_thread.remove_app_observer(_observer)
        except Exception:
            pass
        _observer = None
    if _mdi is not None:
        try:
            _mdi.subWindowActivated.disconnect(_on_subwindow)
        except (RuntimeError, TypeError):
            pass
        _mdi = None
    return True


def registered():
    return sorted(_callbacks)
