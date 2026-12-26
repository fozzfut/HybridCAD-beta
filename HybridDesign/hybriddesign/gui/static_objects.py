# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""PySide's hook on Qt objects that outlive Python, made harmless while Python still runs."""
import atexit
import sys

HOOK = "_PySideInvalidatePtr"
DISARMED = "HybridDesign: static storage, no hook"

_seen = set()
_disarmed = set()
_checked = {}
CHECKED_MAX = 4096
_state = {"installed": False, "released": None}
_api = {}


def _shiboken():
    if "shiboken" not in _api:
        try:
            import shiboken6 as shiboken
        except ImportError:
            shiboken = None
        _api["shiboken"] = shiboken
    return _api["shiboken"]


def _module_handle():
    if "module" not in _api:
        handle = None
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.GetModuleHandleExW
            handle.argtypes = (wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HMODULE))
            handle.restype = wintypes.BOOL
        _api["module"] = handle
    return _api["module"]


def in_static_storage(address):
    handle = _module_handle()
    if handle is None or not address:
        return False
    import ctypes
    from ctypes import wintypes
    module = wintypes.HMODULE()
    return bool(handle(0x4 | 0x2, ctypes.c_void_p(address), ctypes.byref(module)))


def note(watched):
    try:
        address = _shiboken().getCppPointer(watched)[0]
        known = _checked.get(address)
        if known is not None:
            return
        if len(_checked) >= CHECKED_MAX:
            _checked.clear()
        known = _checked[address] = in_static_storage(address)
        if known:
            _seen.add(address)
            install()
    except Exception:
        pass


def _static_addresses():
    from PySide import QtCore
    shiboken = _shiboken()
    addresses = set(_seen)
    for wrapper in shiboken.getAllValidWrappers():
        try:
            if isinstance(wrapper, QtCore.QObject):
                address = shiboken.getCppPointer(wrapper)[0]
                if in_static_storage(address):
                    addresses.add(address)
        except Exception:
            pass
    return addresses


def release():
    shiboken = _shiboken()
    if shiboken is None:
        return 0
    from PySide import QtCore
    taken = 0
    name = HOOK.encode()
    for address in sorted(_static_addresses() - _disarmed):
        try:
            obj = shiboken.wrapInstance(address, QtCore.QObject)
            if name in [bytes(n) for n in obj.dynamicPropertyNames()]:
                obj.setProperty(HOOK, DISARMED)
                _disarmed.add(address)
                taken += 1
        except Exception:
            pass
    _state["released"] = taken
    return taken


def _release_at_exit():
    taken = release()
    if taken:
        try:
            import FreeCAD as App
            App.Console.PrintLog("[HD] exit: PySide's hook replaced on %d Qt object(s) in static storage\n" % taken)
        except Exception:
            pass


def install():
    if not _state["installed"]:
        _state["installed"] = True
        atexit.register(_release_at_exit)
