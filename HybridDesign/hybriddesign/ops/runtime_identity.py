# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Identity of the running application and its loaded fillet kernel."""
import ctypes
import hashlib
import os
from pathlib import Path
import FreeCAD as App


def loaded_paths():
    if os.name == 'nt':
        library = ctypes.WinDLL('kernel32', use_last_error=True)
        library.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        library.GetModuleHandleW.restype = ctypes.c_void_p
        library.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
        paths = []
        for name in (None, 'TKFillet.dll'):
            handle = library.GetModuleHandleW(name)
            if not handle:
                raise RuntimeError('Cannot identify the loaded application or TKFillet')
            buffer = ctypes.create_unicode_buffer(32768)
            if not library.GetModuleFileNameW(handle, buffer, len(buffer)):
                raise ctypes.WinError(ctypes.get_last_error())
            paths.append(Path(buffer.value).resolve())
        return paths

    maps = Path('/proc/self/maps')
    if maps.is_file():
        kernels = {Path(line.split()[-1]).resolve() for line in maps.read_text().splitlines()
                   if '/libTKFillet.so' in line}
        if len(kernels) != 1:
            raise RuntimeError('Cannot identify exactly one loaded TKFillet')
        return [Path('/proc/self/exe').resolve(), kernels.pop()]
    library = ctypes.CDLL(None)
    library._dyld_image_count.restype = ctypes.c_uint32
    library._dyld_get_image_name.argtypes = [ctypes.c_uint32]
    library._dyld_get_image_name.restype = ctypes.c_char_p
    images = [Path(os.fsdecode(library._dyld_get_image_name(i))).resolve()
              for i in range(library._dyld_image_count())]
    kernels = [path for path in images if 'TKFillet' in path.name]
    if len(kernels) != 1:
        raise RuntimeError('Cannot identify exactly one loaded TKFillet')
    return [images[0], kernels[0]]


def current():
    import Part
    executable, kernel = loaded_paths()
    with kernel.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return dict(version=list(App.Version()), executable=str(executable),
                kernel=str(kernel), kernel_sha256=digest)


def mismatch(parent, worker):
    if parent['version'] != worker['version'] or parent['kernel_sha256'] != worker['kernel_sha256']:
        return ('Preview worker uses a different FreeCAD version or fillet kernel. '
                'Restart FreeCAD from the same installation before retrying.')
    return ''


ADDONS = tuple(dict.fromkeys(("HybridDesign", os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))))))


def own_config_args(executable, script, prefix="", bare=False):
    return [str(executable), "-u", prefix + "user.cfg", "-s", prefix + "system.cfg"] + (
        [word for addon in ADDONS for word in ("--disable-addon", addon)] if bare else []) + [os.path.basename(str(script))]
