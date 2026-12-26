# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Native stacks of HybridCAD's GUI thread during a long freeze - a helper PROCESS, started by gui/stall_watch.py."""
import collections
import ctypes
import ctypes.wintypes as W
import json
import os
import sys
import time

INTERVAL_MS = 50
DENSE = 10
PAUSE = 50.0
MAX_FRAMES = 96

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
dbg = ctypes.WinDLL("dbghelp", use_last_error=True)

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
THREAD_GET_CONTEXT, THREAD_SUSPEND_RESUME, THREAD_QUERY_INFORMATION = 0x0008, 0x0002, 0x0040
CTX_SIZE, CONTEXT_FULL = 1232, 0x10000B


class ADDRESS64(ctypes.Structure):
    _fields_ = [("Offset", ctypes.c_uint64), ("Segment", W.WORD), ("Mode", ctypes.c_int)]


class STACKFRAME64(ctypes.Structure):
    _fields_ = [("AddrPC", ADDRESS64), ("AddrReturn", ADDRESS64), ("AddrFrame", ADDRESS64), ("AddrStack", ADDRESS64),
                ("AddrBStore", ADDRESS64), ("FuncTableEntry", ctypes.c_void_p), ("Params", ctypes.c_uint64 * 4),
                ("Far", W.BOOL), ("Virtual", W.BOOL), ("Reserved", ctypes.c_uint64 * 3), ("KdHelp", ctypes.c_byte * 256)]


class SYMBOL_INFOW(ctypes.Structure):
    _fields_ = [("SizeOfStruct", W.ULONG), ("TypeIndex", W.ULONG), ("Reserved", ctypes.c_uint64 * 2), ("Index", W.ULONG),
                ("Size", W.ULONG), ("ModBase", ctypes.c_uint64), ("Flags", W.ULONG), ("Value", ctypes.c_uint64),
                ("Address", ctypes.c_uint64), ("Register", W.ULONG), ("Scope", W.ULONG), ("Tag", W.ULONG),
                ("NameLen", W.ULONG), ("MaxNameLen", W.ULONG), ("Name", ctypes.c_wchar * 1024)]


class IMAGEHLP_MODULEW64(ctypes.Structure):
    _fields_ = [("SizeOfStruct", W.DWORD), ("BaseOfImage", ctypes.c_uint64), ("ImageSize", W.DWORD),
                ("TimeDateStamp", W.DWORD), ("CheckSum", W.DWORD), ("NumSyms", W.DWORD), ("SymType", ctypes.c_int),
                ("ModuleName", ctypes.c_wchar * 32), ("ImageName", ctypes.c_wchar * 256),
                ("LoadedImageName", ctypes.c_wchar * 256), ("LoadedPdbName", ctypes.c_wchar * 256),
                ("CVSig", W.DWORD), ("CVData", ctypes.c_wchar * 780), ("PdbSig", W.DWORD), ("PdbSig70", ctypes.c_byte * 16),
                ("PdbAge", W.DWORD), ("PdbUnmatched", W.BOOL), ("DbgUnmatched", W.BOOL), ("LineNumbers", W.BOOL),
                ("GlobalSymbols", W.BOOL), ("TypeInfo", W.BOOL), ("SourceIndexed", W.BOOL), ("Publics", W.BOOL),
                ("MachineType", W.DWORD), ("Reserved", W.DWORD)]


k32.OpenProcess.restype = W.HANDLE
k32.OpenThread.restype = W.HANDLE
k32.GetThreadContext.argtypes = [W.HANDLE, ctypes.c_void_p]
k32.SuspendThread.argtypes = [W.HANDLE]
k32.ResumeThread.argtypes = [W.HANDLE]
k32.CloseHandle.argtypes = [W.HANDLE]
dbg.SymFunctionTableAccess64.restype = ctypes.c_void_p
dbg.SymFunctionTableAccess64.argtypes = [W.HANDLE, ctypes.c_uint64]
dbg.SymGetModuleBase64.restype = ctypes.c_uint64
dbg.SymGetModuleBase64.argtypes = [W.HANDLE, ctypes.c_uint64]
dbg.StackWalk64.argtypes = [W.DWORD, W.HANDLE, W.HANDLE, ctypes.POINTER(STACKFRAME64), ctypes.c_void_p,
                            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
dbg.SymInitializeW.argtypes = [W.HANDLE, W.LPCWSTR, W.BOOL]
dbg.SymCleanup.argtypes = [W.HANDLE]
dbg.SymFromAddrW.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(SYMBOL_INFOW)]
dbg.SymGetModuleInfoW64.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.POINTER(IMAGEHLP_MODULEW64)]


def _name(hp, a, cache):
    if a in cache:
        return cache[a]
    mi = IMAGEHLP_MODULEW64()
    mi.SizeOfStruct = ctypes.sizeof(IMAGEHLP_MODULEW64)
    mod = mi.ModuleName if dbg.SymGetModuleInfoW64(hp, a, ctypes.byref(mi)) else "?"
    si = SYMBOL_INFOW()
    si.SizeOfStruct = 88
    si.MaxNameLen = 1000
    disp = ctypes.c_uint64(0)
    if dbg.SymFromAddrW(hp, a, ctypes.byref(disp), ctypes.byref(si)):
        text = "%s!%s" % (mod, si.Name)
    else:
        base = dbg.SymGetModuleBase64(hp, a)
        text = "%s!+0x%x" % (mod, a - base) if base else "%s!0x%x" % (mod, a)
    cache[a] = text
    return text


def _walk(hp, ht, fta, gmb):
    out = []
    if k32.SuspendThread(ht) == 0xFFFFFFFF:
        return out
    try:
        raw = ctypes.create_string_buffer(CTX_SIZE + 16)
        addr = (ctypes.addressof(raw) + 15) & ~15
        ctypes.c_uint32.from_address(addr + 0x30).value = CONTEXT_FULL
        if not k32.GetThreadContext(ht, addr):
            return out
        sf = STACKFRAME64()
        sf.AddrPC.Offset = ctypes.c_uint64.from_address(addr + 0xF8).value
        sf.AddrPC.Mode = 3
        sf.AddrStack.Offset = ctypes.c_uint64.from_address(addr + 0x98).value
        sf.AddrStack.Mode = 3
        sf.AddrFrame.Offset = ctypes.c_uint64.from_address(addr + 0xA0).value
        sf.AddrFrame.Mode = 3
        for _ in range(MAX_FRAMES):
            if not dbg.StackWalk64(0x8664, hp, ht, ctypes.byref(sf), ctypes.c_void_p(addr), None, fta, gmb, None):
                break
            if sf.AddrPC.Offset == 0:
                break
            out.append(sf.AddrPC.Offset)
    finally:
        k32.ResumeThread(ht)
    return out


def sample(pid, tid, out_path, stop_path, max_s=600.0):
    hp = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not hp:
        raise OSError("OpenProcess %d failed (%d)" % (pid, ctypes.get_last_error()))
    ht = k32.OpenThread(THREAD_GET_CONTEXT | THREAD_SUSPEND_RESUME | THREAD_QUERY_INFORMATION, False, tid)
    if not ht:
        k32.CloseHandle(hp)
        raise OSError("OpenThread %d failed (%d)" % (tid, ctypes.get_last_error()))
    raw_stacks = []
    t0 = time.perf_counter()
    try:
        dbg.SymSetOptions(0x2 | 0x4 | 0x200)
        dbg.SymInitializeW(hp, None, True)
        fta = ctypes.cast(dbg.SymFunctionTableAccess64, ctypes.c_void_p)
        gmb = ctypes.cast(dbg.SymGetModuleBase64, ctypes.c_void_p)
        while time.perf_counter() - t0 < max_s and not os.path.exists(stop_path):
            began = time.perf_counter()
            stack = _walk(hp, ht, fta, gmb)
            took = time.perf_counter() - began
            if not stack:
                break
            raw_stacks.append(tuple(stack))
            time.sleep(min(5.0, max(INTERVAL_MS / 1000.0, took * PAUSE if len(raw_stacks) > DENSE else 0.0)))
        cache = {}
        stacks = collections.Counter()
        for s in raw_stacks:
            names = []
            for a in s:
                n = _name(hp, a, cache)
                if not names or names[-1] != n:
                    names.append(n)
            stacks[tuple(names)] += 1
        dbg.SymCleanup(hp)
    finally:
        k32.CloseHandle(ht)
        k32.CloseHandle(hp)
    own, incl = collections.Counter(), collections.Counter()
    for names, n in stacks.items():
        if names:
            own[names[0]] += n
        for f in set(names):
            incl[f] += n
    data = {"pid": pid, "tid": tid, "samples": len(raw_stacks), "interval_ms": INTERVAL_MS,
            "seconds": round(time.perf_counter() - t0, 2),
            "self": own.most_common(40), "inclusive": incl.most_common(80),
            "stacks": [[n, list(names)] for names, n in stacks.most_common(30)]}
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, out_path)
    return data


if __name__ == "__main__":
    a = sys.argv[1:]
    sample(int(a[0]), int(a[1]), a[2], a[3], float(a[4]) if len(a) > 4 else 600.0)
