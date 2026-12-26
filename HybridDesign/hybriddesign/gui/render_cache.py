# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Render cache: pin Coin's render and bounding-box caches ON on the roots of view providers that are SMALL enough to pay for it, and leave the heavy ones at Coin's AUTO."""
import os
import time

from hybriddesign.gui.provider_object import provider_object
import FreeCAD as App
from hybriddesign import main_thread

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "RenderCache"
PREF_MAX = "RenderCacheMaxTriangles"
DEFAULT_MAX_TRIANGLES = 100000

ON = 1
AUTO = 2


RE_MESH_PROPS = frozenset(("Visibility", "Deviation", "AngularDeflection", "DisplayMode", "Shape"))

LINK_PROPS = frozenset(("LinkedObject", "ElementCount", "ElementList", "ShowElement", "LinkTransform", "Scale",
                        "ScaleVector", "LinkCopyOnChange"))

COUNT_SLICE_MS = 8.0
TURN_MS = 30.0
TICK_MS = 12.0
MEMO_CAP = 200000


_hook = None
_app_hook = None
_sel_hook = None
_param_hook = None
_param_group = None
_on = None
_max = None
_triangles = {}
_written = {}
_largest = {}
_version = 0
_pending = set()
_restore = set()
_pending_timer = False
_memo = {}
_parents = {}
_switch_of = {}
_sensors = {}
_switch_seen = {}
_turn_progress = [False]
_lit_by = {}
_lit = {}
_turn_spent = 0.0
_turn_armed = False
_verify = os.environ.get("HD_RCACHE_VERIFY") == "1"
_verify_stats = {"checked": 0, "mismatch": 0}
_verify_log = []
_verify_hook = None
_stats = {"counts": 0, "late": 0, "groups": 0, "ms": 0.0, "sensor_calls": 0}
_cointools = None
LATE = "late"
_UNSET = object()


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


def max_triangles():
    return max(0, App.ParamGet(PREF_GROUP).GetInt(PREF_MAX, DEFAULT_MAX_TRIANGLES))


def set_max_triangles(limit):
    App.ParamGet(PREF_GROUP).SetInt(PREF_MAX, max(0, int(limit)))
    if _param_hook is None or _max != max_triangles():
        apply_preference()
    return max_triangles()


def set_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    if _param_hook is None or _on != bool(on):
        return apply_preference()
    return bool(on)


def wanted_value(triangles, on=None, limit=None):
    on = enabled() if on is None else on
    limit = max_triangles() if limit is None else limit
    if not on:
        return AUTO
    if limit and triangles > limit:
        return AUTO
    return ON


def counts_under(root):
    try:
        from pivy import coin
        action = coin.SoSearchAction()
        action.setType(coin.SoIndexedFaceSet.getClassTypeId())
        action.setInterest(coin.SoSearchAction.ALL)
        action.setSearchingAll(True)
        action.apply(root)
        paths = action.getPaths()
        sizes = [paths[i].getTail().coordIndex.getNum() // 4 for i in range(paths.getLength())]
        return sum(sizes), max(sizes) if sizes else 0
    except Exception:
        return None


def triangles_under(root):
    counts = counts_under(root)
    return None if counts is None else counts[0]


def _tools():
    global _cointools
    if _cointools is None:
        from pivy import coin
        from pivy import _coin
        special = []
        for name in ("File", "SmSwitchboard"):
            t = coin.SoType.fromName(name)
            if not t.isBad():
                special.append(t)
        _cointools = (coin.cast, _coin.SbPList_get, coin.SoIndexedFaceSet.getClassTypeId(),
                      coin.SoBaseKit.getClassTypeId(), coin.SoBaseKit, coin.SoSwitch.getClassTypeId(),
                      coin.SoNodeSensor, tuple(special))
    return _cointools


def _search_counts(node):
    from pivy import coin
    action = coin.SoSearchAction()
    action.setType(coin.SoIndexedFaceSet.getClassTypeId())
    action.setInterest(coin.SoSearchAction.ALL)
    action.setSearchingAll(True)
    action.apply(node)
    paths = action.getPaths()
    sizes = [paths[i].getTail().coordIndex.getNum() // 4 for i in range(paths.getLength())]
    return sum(sizes), max(sizes) if sizes else 0, len(sizes)


def _link(child, parent):
    held = _parents.get(child)
    if held is None:
        _parents[child] = parent
    elif held != parent:
        if isinstance(held, set):
            held.add(parent)
        else:
            _parents[child] = {held, parent}


def _purge_up(start):
    stack, seen = [start], set()
    while stack:
        addr = stack.pop()
        if addr in seen:
            continue
        seen.add(addr)
        if _memo.pop(addr, None) is None:
            continue
        up = _parents.get(addr)
        if up is None:
            continue
        if isinstance(up, set):
            stack.extend(up)
        else:
            stack.append(up)


def _switch_child_changed(child, _sensor):
    _stats["sensor_calls"] += 1
    for switch in _switch_of.get(child, ()):
        _purge_up(switch)


def _watch(node, addr, switch, sensor_class):
    owners = _switch_of.get(addr)
    if owners is None:
        _switch_of[addr] = {switch}
    else:
        owners.add(switch)
    sensor = _sensors.get(addr)
    if sensor is None:
        sensor = sensor_class(_switch_child_changed, addr)
        sensor.setPriority(0)
        _sensors[addr] = sensor
        sensor.attach(node)
    elif sensor.getAttachedNode() is None:
        sensor.attach(node)


def _unwatch(addr, switch):
    owners = _switch_of.get(addr)
    if not owners or switch not in owners:
        return
    owners.discard(switch)
    if not owners:
        _switch_of.pop(addr, None)
        sensor = _sensors.pop(addr, None)
        if sensor is not None:
            sensor.detach()


def _hidden_children(raw, raws, cast):
    which = cast(raw, "SoSwitch").whichChild.getValue()
    if which in (-2, -3):
        return set()
    first = {}
    for i, child in enumerate(raws):
        first.setdefault(int(child), i)
    if which == -1:
        return set(first)
    return set(a for a, i in first.items() if i != which)


def _reset_memo():
    for sensor in _sensors.values():
        try:
            sensor.detach()
        except Exception:
            pass
    _sensors.clear()
    _switch_of.clear()
    _switch_seen.clear()
    _parents.clear()
    _memo.clear()


def _dag_counts(root, deadline=None):
    cast, get, faceset, kit, kitclass, switch, sensor_class, special = _tools()
    kits_are_leaves = not kitclass.isSearchingChildren()
    memo = _memo
    if len(memo) > MEMO_CAP or len(_parents) > 2 * MEMO_CAP or len(_sensors) > MEMO_CAP // 2:
        _reset_memo()
    clock = time.perf_counter
    done = {}
    active = set()
    back = set()
    volatile = set()
    finished = 0
    top = int(root.this)
    stack = [[root, top, None, root.this]]
    while stack:
        entry = stack[-1]
        node, addr, kids, raw = entry
        if kids is None:
            if addr in done:
                stack.pop()
                continue
            nid = node.getNodeId()
            hit = memo.get(addr)
            if hit is not None and hit[0] == nid:
                done[addr] = hit[1:]
                stack.pop()
                continue
            if node.isOfType(faceset):
                n = cast(raw, "SoIndexedShape").coordIndex.getNum() // 4
                done[addr] = (n, n, 1)
                stack.pop()
                continue
            if special and any(node.isOfType(t) for t in special):
                done[addr] = _search_counts(node)
                volatile.add(addr)
                stack.pop()
                continue
            children = None if (kits_are_leaves and node.isOfType(kit)) else node.getChildren()
            count = children.getLength() if children is not None else 0
            if not count:
                done[addr] = (0, 0, 0)
                stack.pop()
                continue
            if deadline is not None and (finished or _turn_progress[0]) and clock() > deadline:
                return LATE
            raws = [get(children, i) for i in range(count)]
            entry[2] = (nid, raws)
            active.add(addr)
            hidden = None
            if node.isOfType(switch) and _switch_seen.get(addr) != nid:
                hidden = _hidden_children(raw, raws, cast)
            for child in raws:
                a = int(child)
                _link(a, addr)
                if a in active:
                    back.add((addr, a))
                    continue
                fresh = a not in done
                if fresh or hidden is not None:
                    wrapped = cast(child, "SoNode")
                    if hidden is not None:
                        if a in hidden:
                            _watch(wrapped, a, addr, sensor_class)
                        else:
                            _unwatch(a, addr)
                    if fresh:
                        stack.append([wrapped, a, None, child])
            if hidden is not None:
                _switch_seen[addr] = nid
            continue
        nid, raws = kids
        active.discard(addr)
        total = largest = paths = 0
        unsure = False
        for child in raws:
            a = int(child)
            if (addr, a) in back:
                unsure = True
                continue
            if a in volatile:
                unsure = True
            s, l, p = done[a]
            total += s
            paths += p
            if p and l > largest:
                largest = l
        value = (total, largest, paths)
        if unsure:
            volatile.add(addr)

        else:
            memo[addr] = (nid, total, largest, paths)
        done[addr] = value
        finished += 1
        _turn_progress[0] = True
        stack.pop()
    _stats["groups"] += finished
    return done[top]


def counts_fast(root, deadline=None, label=None):
    try:
        result = _dag_counts(root, deadline)
    except Exception as exc:
        App.Console.PrintLog("[HD] render cache: a root was not walked (%s)\n" % exc)
        return None
    if result is LATE:
        return LATE
    counts = (result[0], result[1] if result[2] else 0)
    if _verify:
        reference = counts_under(root)
        _verify_stats["checked"] += 1
        if reference is not None and tuple(reference) != counts:
            _verify_stats["mismatch"] += 1
            if len(_verify_log) < 50:
                _verify_log.append((label, tuple(reference), counts))
            App.Console.PrintLog("[HD] render cache verify: %s counts_under %s, DAG sum %s\n"
                                 % (label, reference, counts))
            if _verify_hook is not None:
                _verify_hook(root, label, reference, counts)
    return counts


def set_verify(on):
    global _verify
    was = _verify
    _verify = bool(on)
    return was


def verify_stats():
    return dict(_verify_stats), list(_verify_log)


def reset_stats():
    _verify_stats.update(checked=0, mismatch=0)
    del _verify_log[:]
    _stats.update(counts=0, late=0, groups=0, ms=0.0, sensor_calls=0)


def count_stats():
    out = dict(_stats)
    out.update(memo=len(_memo), parents=len(_parents), sensors=len(_sensors))
    return out


def _turn_end():
    global _turn_armed
    _turn_armed = False
    _turn_progress[0] = False


def _deadline():
    global _turn_armed, _turn_spent
    if not App.GuiUp or _verify:
        return None
    if not _turn_armed:
        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, _turn_end)
        except Exception:
            return None
        _turn_armed = True
        _turn_spent = 0.0
        _turn_progress[0] = False
    left = TURN_MS / 1000.0 - _turn_spent
    return time.perf_counter() + max(0.0, min(COUNT_SLICE_MS / 1000.0, left))


def _counted(root, deadline, label=None):
    global _turn_spent
    t = time.perf_counter()
    counts = counts_fast(root, deadline, label)
    spent = time.perf_counter() - t
    _turn_spent += spent
    _stats["counts"] += 1
    _stats["ms"] += spent * 1000.0
    if counts is LATE:
        _stats["late"] += 1
    return counts


def _object_of(vp):
    return provider_object(vp)


def _key_of(obj):
    try:
        return (obj.Document.Name, obj.Name)
    except Exception:
        return None


def _key(vp):
    return _key_of(_object_of(vp))


def _unmeshed(vp, triangles, obj=None):
    if triangles:
        return False
    try:
        obj = _object_of(vp) if obj is None else obj
        if obj is None or "Shape" not in obj.PropertiesList:
            return False
        shape = obj.Shape
        return shape is not None and not shape.isNull()
    except Exception:
        return False


def holders_of(obj):
    try:
        holders = obj.InList
    except Exception:
        return []
    out = []
    for holder in holders or ():
        try:
            if getattr(holder, "ViewObject", None) is not None:
                out.append(holder)
        except Exception:
            continue
    return out


def _in_edit(obj, vp=None):
    try:
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(obj.Document.Name)
        editing = gdoc.getInEdit()
    except Exception:
        return False
    if editing is None:
        return False
    edited = _object_of(editing)
    if edited is not None:
        return edited == obj
    try:
        vp = obj.ViewObject if vp is None else vp
        return editing.RootNode.this == vp.RootNode.this
    except Exception:
        return False


def recount_holders(obj, delta, deadline=_UNSET):
    n = 0
    if not delta:
        return n
    for holder in holders_of(obj):
        if _queue_holder(holder, False):
            n += 1
    return n


_holders = {}


def _queue_holder(holder, links_only):
    try:
        if links_only and not _is_link(holder):
            return False
        hkey = _key_of(holder)
        if hkey is None:
            return False
        vp = holder.ViewObject
        if vp is None:
            return False
        if not (hkey in _lit or _in_edit(holder, vp)):
            pin(vp, AUTO, hkey)
        owed = _holders.get(hkey)
        _holders[hkey] = (bool((owed[0] if owed else True) and links_only), holder)
        _schedule(hkey)
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] render cache: a holder was not queued (%s)\n" % exc)
        return False


def _holder_counted(key, obj, before):
    owed = _holders.pop(key, None)
    if owed is None or obj is None:
        return
    if _is_link(obj):
        _schedule(key)
    if before is not None and _triangles.get(key) == before:
        for holder in holders_of(obj):
            _queue_holder(holder, True)


def _is_link(obj):
    try:
        return obj.isDerivedFrom("App::Link") or obj.hasExtension("App::LinkBaseExtension")
    except Exception:
        return False


def pin(vp, value, key=None):
    if key is not None and _written.get(key) == value:
        return True
    try:
        root = vp.RootNode
        root.renderCaching = value
        root.boundingBoxCaching = value
    except Exception:
        return False
    if key is not None:
        _written[key] = value
    return True


def root_state(vp):
    try:
        root = vp.RootNode
        return root.renderCaching.getValue(), root.boundingBoxCaching.getValue()
    except Exception:
        return None


def evaluate(vp, on=None, limit=None, in_edit=False, key=None, obj=None, propagate=True, deadline=_UNSET):
    if obj is None:
        obj = _object_of(vp)
    if key is None:
        key = _key_of(obj)
    try:
        root = vp.RootNode
    except Exception:
        return None
    if deadline is _UNSET:
        deadline = _deadline()
    counts = _counted(root, deadline, key)
    if counts is None:
        return None
    if counts is LATE:
        _schedule(key if key is not None else _SWEEP)
        return AUTO if pin(vp, AUTO, key) else None
    triangles, largest = counts
    delta = 0
    if key is not None:
        delta = triangles - (_triangles.get(key) or 0)
        _triangles[key] = triangles
        if _largest.get(key) != largest:
            _largest[key] = largest
            _bump()
    if in_edit or (key is not None and key in _lit):
        value = AUTO
    elif _unmeshed(vp, triangles, obj):
        value = AUTO
    else:
        value = wanted_value(triangles, on, limit)
    result = value if pin(vp, value, key) else None
    if delta and _on and obj is not None and propagate:
        recount_holders(obj, delta, deadline)
    return result


def reevaluate(vp, key=None, obj=None):
    if not _on:
        return None
    try:
        if obj is None:
            obj = _object_of(vp)
        return evaluate(vp, _on, _max, in_edit=_in_edit(obj, vp) if obj is not None else False, key=key, obj=obj)
    except Exception as exc:
        App.Console.PrintLog("[HD] render cache: a root was not re-evaluated (%s)\n" % exc)
        return None


def triangles_of(doc_name=None):
    if doc_name is None:
        doc_name = getattr(App.ActiveDocument, "Name", None)
    return {name: n for (d, name), n in _triangles.items() if d == doc_name}


def document_triangles(doc_name=None):
    counts = triangles_of(doc_name)
    if not counts:
        return 0, 0
    return sum(counts.values()), max(counts.values())


def largest_shape(doc_name=None):
    if doc_name is None:
        doc_name = getattr(App.ActiveDocument, "Name", None)
    return max([n for (d, _name), n in _largest.items() if d == doc_name] or [0])


def version():
    return _version


def _bump():
    global _version
    _version += 1


_SWEEP = ("", "")


def _retry_later(ms=150):
    global _pending_timer
    if _pending_timer or not App.GuiUp:
        return
    _pending_timer = True
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(ms, _flush)
    except Exception:
        _pending_timer = False


def _arm():
    global _pending_timer
    if _pending_timer or not App.GuiUp:
        return
    _pending_timer = True
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, _flush)
    except Exception:
        _pending_timer = False


def _schedule(key):
    if key is None:
        return
    _pending.add(key)
    _arm()


def recount_later(key):
    if _on:
        _schedule(key)


def _sweep(deadline=None):
    n = 0
    for doc in list(App.listDocuments().values()):
        if not _scene_doc(doc):
            continue
        for obj in getattr(doc, "Objects", ()):
            key = _key_of(obj)
            if key is None or key in _triangles or key in _pending:
                continue
            if deadline is not None and time.perf_counter() > deadline:
                return None
            vp = getattr(obj, "ViewObject", None)
            if vp is None:
                continue
            try:
                if evaluate(vp, _on, _max, in_edit=_in_edit(obj, vp), key=key, obj=obj,
                            deadline=deadline) is not None:
                    n += 1
            except Exception as exc:
                App.Console.PrintLog("[HD] render cache: %s.%s not counted in the sweep (%s)\n"
                                     % (key[0], key[1], exc))
    return n


def _evaluate_key(doc_name, name, deadline):
    import FreeCADGui as Gui
    try:
        gdoc = Gui.getDocument(doc_name)
        doc = App.getDocument(doc_name)
        obj = doc.getObject(name) if doc is not None else None
        vp = gdoc.getObject(name) if gdoc is not None and obj is not None else None
    except Exception:
        vp = None
    if vp is None and (doc_name, name) in _holders:
        try:
            obj = _holders[(doc_name, name)][1]
            vp = obj.ViewObject
        except Exception:
            vp = None
    if vp is None:
        _holders.pop((doc_name, name), None)
        return
    key = (doc_name, name)
    before = _triangles.get(key)
    try:
        evaluate(vp, _on, _max, in_edit=_in_edit(obj, vp), key=key, obj=obj, deadline=deadline)
    except Exception as exc:
        App.Console.PrintLog("[HD] render cache: %s.%s not re-evaluated (%s)\n" % (doc_name, name, exc))
        _holders.pop(key, None)
        return
    if key in _holders and key not in _pending:
        _holder_counted(key, obj, before)


def _flush(budget=True):
    global _pending_timer
    _pending_timer = False
    if not _on:
        _pending.clear()
        _restore.clear()
        return
    from hybriddesign import kernel_gate
    if budget and (kernel_gate.in_operation() or main_thread.restore_running()):
        _retry_later()
        return
    _turn_progress[0] = False
    deadline = time.perf_counter() + TICK_MS / 1000.0 if (budget and App.GuiUp and not _verify) else None
    while _restore:
        if deadline is not None and time.perf_counter() > deadline:
            break
        key = _restore.pop()
        if key in _lit:
            continue
        _evaluate_key(key[0], key[1], deadline)
    while _pending:
        if deadline is not None and time.perf_counter() > deadline:
            break
        key = _pending.pop()
        if key == _SWEEP:
            if _sweep(deadline) is None:
                _pending.add(_SWEEP)
            continue
        _evaluate_key(key[0], key[1], deadline)
    if _pending or _restore:
        _arm()


def queue_empty():
    return not _pending and not _restore


def flush_pending():
    for _ in range(1000):
        _flush(budget=False)
        if not _pending and not _restore:
            break


def _forget(doc_name, name=None):
    def known(keys):
        if name is None:
            return [k for k in keys if k[0] == doc_name]
        return [(doc_name, name)] if (doc_name, name) in keys else []
    for table in (_triangles, _written, _largest, _shapes, _holders):
        for key in known(table):
            table.pop(key, None)
    _bump()
    for queue in (_pending, _restore):
        for key in known(queue):
            queue.discard(key)
    gone = known(_lit)
    for key in gone:
        _lit.pop(key, None)
    for entry, keys in list(_lit_by.items()):
        if known(keys):
            _lit_by[entry] = frozenset(k for k in keys if k not in gone)
            _drop_entry(entry, restore="later")
    if name is None:
        _reset_memo()


def _path_keys(doc_name, obj_name, sub):
    try:
        top = App.getDocument(doc_name).getObject(obj_name)
    except Exception:
        return frozenset()
    if top is None:
        return frozenset()
    objs = [top]
    try:
        for o in top.getSubObjectList(sub or "") or ():
            if o is not None and o not in objs:
                objs.append(o)
    except Exception:
        pass
    for o in list(objs):
        try:
            linked = o.getLinkedObject(True)
        except Exception:
            linked = None
        if linked is not None and linked not in objs:
            objs.append(linked)
    return frozenset(k for k in (_key_of(o) for o in objs) if k is not None)


def _vp_of_key(key):
    try:
        obj = App.getDocument(key[0]).getObject(key[1])
        return obj, getattr(obj, "ViewObject", None)
    except Exception:
        return None, None


def _light(entry, doc_name, obj_name, sub):
    if not _on or entry in _lit_by:
        return
    keys = _path_keys(doc_name, obj_name, sub)
    _lit_by[entry] = keys
    for key in keys:
        _lit[key] = _lit.get(key, 0) + 1
        if _lit[key] == 1:
            _obj, vp = _vp_of_key(key)
            if vp is not None:
                pin(vp, AUTO, key)


def _drop_entry(entry, restore=True):
    keys = _lit_by.pop(entry, ())
    _release(keys, restore)


def _release(keys, restore=True):
    for key in keys:
        left = _lit.get(key, 0) - 1
        if left > 0:
            _lit[key] = left
            continue
        _lit.pop(key, None)
        if restore and _on:
            _restore.add(key)
    if _restore:
        _arm()


def _drop_kind(kind, doc_name=None):
    for entry in [e for e in _lit_by if e[0] == kind and (not doc_name or e[1] == doc_name)]:
        _drop_entry(entry)


def _relight():
    old = list(_lit_by.values())
    _lit_by.clear()
    try:
        _light_current()
    finally:
        for keys in old:
            _release(keys)


def _light_current():
    if not _on:
        return
    try:
        import FreeCADGui as Gui
        for sel in Gui.Selection.getSelectionEx("", 0):
            subs = list(sel.SubElementNames) or [""]
            for sub in subs:
                _light(("sel", sel.DocumentName, sel.ObjectName, sub), sel.DocumentName, sel.ObjectName, sub)
        pre = Gui.Selection.getPreselection()
        if pre is not None and pre.ObjectName:
            sub = pre.SubElementNames[0] if pre.SubElementNames else ""
            _light(("pre", pre.DocumentName, pre.ObjectName, sub), pre.DocumentName, pre.ObjectName, sub)
    except Exception as exc:
        App.Console.PrintLog("[HD] render cache: the selection was not read (%s)\n" % exc)


class _SelectionHook(object):
    def addSelection(self, doc, obj, sub, pnt=None):
        try:
            _light(("sel", doc, obj, sub or ""), doc, obj, sub)
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: selection not followed (%s)\n" % exc)

    def removeSelection(self, doc, obj, sub):
        try:
            _drop_entry(("sel", doc, obj, sub or ""))
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: selection not followed (%s)\n" % exc)

    def setSelection(self, doc):
        try:
            _relight()
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: selection not followed (%s)\n" % exc)

    def clearSelection(self, doc):
        try:
            _drop_kind("sel", doc)
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: selection not followed (%s)\n" % exc)

    def setPreselection(self, doc, obj, sub):
        try:
            entry = ("pre", doc, obj, sub or "")
            if entry in _lit_by:
                return
            before = [e for e in _lit_by if e[0] == "pre"]
            _light(entry, doc, obj, sub)
            for old in before:
                _drop_entry(old)
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: preselection not followed (%s)\n" % exc)

    def removePreselection(self, doc, obj, sub):
        try:
            _drop_kind("pre")
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: preselection not followed (%s)\n" % exc)


def apply_document(gdoc, on, limit=None, deadline=None):
    editing = None
    try:
        editing = gdoc.getInEdit()
    except Exception:
        pass
    edit_obj = provider_object(editing) if editing is not None else None
    limit = max_triangles() if limit is None else limit
    n = 0
    doc = getattr(gdoc, "Document", None)
    if on and doc is not None and not _scene_doc(doc):
        return n
    for obj in getattr(doc, "Objects", ()):
        vp = getattr(obj, "ViewObject", None)
        if vp is None:
            continue
        in_edit = obj is edit_obj or obj == edit_obj
        key = _key_of(obj)
        if on:
            if deadline is not None and time.perf_counter() > deadline and key is not None:
                known = _triangles.get(key)
                if known:
                    pin(vp, AUTO if (in_edit or key in _lit) else wanted_value(known, True, limit), key)
                _schedule(key)
                continue
            if evaluate(vp, True, limit, in_edit=in_edit, key=key, obj=obj,
                        deadline=deadline if deadline is not None else _UNSET) is not None:
                n += 1
        elif pin(vp, AUTO, key):
            n += 1
    if on:
        count_owed_holders(deadline)
    return n


def count_owed_holders(deadline=None):
    n = 0
    for _ in range(64):
        owed = [key for key in _holders if key in _pending]
        if not owed:
            break
        for key in owed:
            if deadline is not None and time.perf_counter() > deadline:
                return n
            _pending.discard(key)
            _evaluate_key(key[0], key[1], deadline)
            n += 1
    return n


def apply_all(on, limit=None):
    import FreeCADGui as Gui
    deadline = time.perf_counter() + TURN_MS / 1000.0 if (on and App.GuiUp and not _verify) else None
    n = 0
    for name in list(App.listDocuments().keys()):
        try:
            gdoc = Gui.getDocument(name)
        except Exception:
            gdoc = None
        if gdoc is not None:
            n += apply_document(gdoc, on, limit, deadline)
    return n


def apply_preference():
    global _on, _max
    _on = enabled()
    _max = max_triangles()
    if _on:
        _relight()
    else:
        for entry in list(_lit_by):
            _drop_entry(entry, restore=False)
        _lit.clear()
        _shapes.clear()
    n = apply_all(_on, _max)
    pinned = sum(1 for v in _written.values() if v == ON)
    App.Console.PrintLog("[HD] render cache %s on %d view provider roots (%d pinned, limit %s triangles)\n"
                         % ("evaluated" if _on else "back to AUTO", n, pinned, _max or "none"))
    return _on


class _GuiDocumentHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}
    HD_PROPS = {"slotChangedObject": RE_MESH_PROPS}

    def copy_restored(self, doc):
        if not _on or not _scene_doc(doc):
            return
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc.Name)
        for obj in doc.Objects:
            vp = gdoc.getObject(obj.Name) if gdoc is not None else None
            if vp is None:
                continue
            key = _key(vp)
            _schedule(key if key is not None else _SWEEP)

    def slotCreatedObject(self, vp):
        if _on:
            try:
                if not _scene_doc(vp.Object.Document):
                    return
            except Exception:
                pass
            value = evaluate(vp, _on, _max)
            key = _key(vp)
            if key is None:
                _schedule(_SWEEP)
            elif value == AUTO:
                _schedule(key)

    def slotDeletedObject(self, vp):
        key = _key(vp)
        if key is not None:
            _forget(*key)

    def slotDeletedDocument(self, gdoc):
        try:
            _forget(gdoc.Document.Name)
        except Exception:
            pass

    def slotChangedObject(self, vp, prop):
        if _on and prop in RE_MESH_PROPS:
            try:
                if not _scene_doc(vp.Object.Document):
                    return
            except Exception:
                pass
            _schedule(_key(vp))

    def slotInEdit(self, vp):
        if _on:
            pin(vp, AUTO, _key(vp))

    def slotResetEdit(self, vp):
        if _on:
            evaluate(vp, _on, _max)


_shapes = {}


def _scene_doc(doc):
    return not getattr(doc, "Temporary", False)


def _same_shape(key, obj):
    try:
        shape = obj.Shape
    except Exception:
        return False
    last = _shapes.get(key)
    _shapes[key] = shape
    if last is None:
        return False
    try:
        return not shape.isNull() and shape.isPartner(last)
    except Exception:
        return False


class _AppDocumentHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP}

    def copy_restored(self, doc):
        if not _on or not _scene_doc(doc):
            return
        for obj in doc.Objects:
            try:
                if "Shape" in obj.PropertiesList:
                    _shapes[(doc.Name, obj.Name)] = obj.Shape
            except Exception:
                pass

    def slotChangedObject(self, obj, prop):
        if not _on or (prop not in ("Shape", "Visibility") and prop not in LINK_PROPS):
            return
        try:
            if not _scene_doc(obj.Document):
                return
            key = (obj.Document.Name, obj.Name)
        except Exception:
            return
        if prop == "Shape" and _same_shape(key, obj):
            return
        from hybriddesign import kernel_gate

        if prop == "Shape" and not kernel_gate.in_operation() and not main_thread.restoring(obj):
            vp = getattr(obj, "ViewObject", None)
            if vp is not None:
                try:
                    evaluate(vp, _on, _max, in_edit=_in_edit(obj, vp), key=key, obj=obj)
                except Exception:
                    pass
        _schedule(key)

    def slotDeletedDocument(self, doc):
        try:
            _forget(doc.Name)
        except Exception:
            pass


class _ParamHook(object):
    def onChange(self, grp, name):
        if name not in (PREF, PREF_MAX):
            return
        try:
            if enabled() != _on or max_triangles() != _max:
                apply_preference()
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache preference not applied: %s\n" % exc)


def install():
    global _hook, _app_hook, _sel_hook, _param_hook, _param_group, _on, _max
    if not App.GuiUp:
        return None
    import FreeCADGui as Gui
    _on = enabled()
    _max = max_triangles()
    if _hook is None:
        hook = _GuiDocumentHook()
        main_thread.add_gui_observer(hook)
        _hook = hook
    if _app_hook is None:
        app_hook = _AppDocumentHook()
        try:
            main_thread.add_app_observer(app_hook)
            _app_hook = app_hook
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: no App observer (%s)\n" % exc)
    if _sel_hook is None:
        sel_hook = _SelectionHook()
        try:
            Gui.Selection.addObserver(sel_hook, 0)
            _sel_hook = sel_hook
        except Exception as exc:
            App.Console.PrintLog("[HD] render cache: no selection observer (%s)\n" % exc)
    if _param_hook is None:
        _param_group = App.ParamGet(PREF_GROUP)
        _param_hook = _ParamHook()
        _param_group.Attach(_param_hook)
    if _on and App.listDocuments():
        _relight()
        apply_all(True, _max)
    return _hook


def uninstall(restore=True):
    global _hook, _app_hook, _sel_hook, _param_hook, _param_group, _on, _max
    import FreeCADGui as Gui
    if _hook is not None:
        try:
            main_thread.remove_gui_observer(_hook)
        except Exception:
            pass
        _hook = None
    if _app_hook is not None:
        try:
            main_thread.remove_app_observer(_app_hook)
        except Exception:
            pass
        _app_hook = None
    if _sel_hook is not None:
        try:
            Gui.Selection.removeObserver(_sel_hook)
        except Exception:
            pass
        _sel_hook = None
    if _param_hook is not None:
        try:
            _param_group.Detach(_param_hook)
        except Exception:
            pass
        _param_hook = None
        _param_group = None
    _on = None
    _max = None
    if restore:
        apply_all(False)
    _triangles.clear()
    _written.clear()
    _largest.clear()
    _bump()
    _pending.clear()
    _restore.clear()
    _shapes.clear()
    _lit_by.clear()
    _lit.clear()
    _reset_memo()


def installed():
    return _hook is not None
