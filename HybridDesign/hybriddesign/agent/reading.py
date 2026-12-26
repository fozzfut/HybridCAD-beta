# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What the agent of a review task may read while its full access is off: the folders of the project and those the user added (preference AgentReadDirs, "Folders it may read" of the setup window) - nothing else of the computer."""
import os

WHERE = "HybridDesign > Review > Set Up Agent and Voice"


def real(path):
    path = os.path.realpath(path)
    for mark, plain in (("\\\\?\\UNC\\", "\\\\"), ("\\\\?\\", ""), ("\\\\.\\", "")):
        if path[:len(mark)].upper() == mark:
            path = os.path.realpath(plain + path[len(mark):])
            break
    return os.path.normcase(path)


def long(path):
    if os.name != "nt" or "~" not in path:
        return path
    import ctypes
    out = ctypes.create_unicode_buffer(32768)
    return out.value if ctypes.windll.kernel32.GetLongPathNameW(path, out, len(out)) else path


def _under(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def within(path, folders):
    return under_one(path, [real(folder) for folder in folders])


def under_one(path, roots):
    path = real(path)
    return any(_under(path, root) for root in roots)


def too_wide(folder):
    folder = real(folder)
    return os.path.dirname(folder) == folder or _under(real(os.path.expanduser("~")), folder)


def of_files(files):
    return unique(d for d in (os.path.dirname(os.path.abspath(f)) for f in files if f) if not too_wide(d))


def added(text):
    return unique(os.path.abspath(d.strip()) for d in text.split(";") if d.strip())


def unique(folders):
    out = {}
    for folder in folders:
        if os.path.isdir(folder):
            out.setdefault(real(folder), long(folder))
    return list(out.values())


def refusal(path, folders):
    return ("%s is not in a folder you may read (%s). Do not look for another way to it: ask the user to put the file there, "
            "or to add its folder in %s" % (path, "; ".join(folders) or "none", WHERE))


def said(folders):
    if folders is None:
        return "The user switched the reading of files off: work from the part, the task and the web."
    if not folders:
        return "You may read no files of the computer: the part lies in the root of a disk or in the user's own folder."
    return ("The files you may read are those in %s and below; the rest of the computer is closed. When you need a file from "
            "elsewhere, do not look for a way around: ask the user to put it there, or to add its folder in %s."
            % ("; ".join(folders), WHERE))
