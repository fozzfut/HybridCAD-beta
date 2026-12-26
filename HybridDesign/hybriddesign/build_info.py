# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Which HybridDesign this is: one line for the Report view at start-up."""
import os
import re


def _read(path):
    try:
        with open(path, "rt", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def package_fields(root):
    text = _read(os.path.join(root, "package.xml")) or ""
    version = re.search(r"<version>\s*([^<\s]+)\s*</version>", text)
    date = re.search(r"<date>\s*([^<\s]+)\s*</date>", text)
    return (version.group(1) if version else "?"), (date.group(1) if date else "?")


def _git_dir(root):
    dot = os.path.join(root, ".git")
    if os.path.isdir(dot):
        return dot
    text = _read(dot)
    if text and text.startswith("gitdir:"):
        path = text.split(":", 1)[1].strip()
        return path if os.path.isabs(path) else os.path.normpath(os.path.join(root, path))
    return None


def _common_dir(git_dir):
    text = _read(os.path.join(git_dir, "commondir"))
    if text:
        path = text.strip()
        return path if os.path.isabs(path) else os.path.normpath(os.path.join(git_dir, path))
    return git_dir


def git_id(root):
    git_dir = _git_dir(root)
    if not git_dir:
        return None
    head = (_read(os.path.join(git_dir, "HEAD")) or "").strip()
    if not head:
        return None
    if not head.startswith("ref:"):
        return head[:7] + " (detached)"
    ref = head.split(":", 1)[1].strip()
    branch = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    for base in (git_dir, _common_dir(git_dir)):
        sha = (_read(os.path.join(base, *ref.split("/"))) or "").strip()
        if sha:
            return "%s (%s)" % (sha[:7], branch)
        packed = _read(os.path.join(base, "packed-refs")) or ""
        for line in packed.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == ref:
                return "%s (%s)" % (parts[0][:7], branch)
    return "? (%s)" % branch


def describe(root):
    version, date = package_fields(root)
    build = (_read(os.path.join(root, "BUILD_ID")) or "").strip().splitlines()
    if build and build[0].strip():
        ident = build[0].strip()
    else:
        found = git_id(root)
        ident = ("git " + found) if found else None
    parts = ["HybridDesign %s" % version]
    if ident:
        parts.append(ident)
    return "%s, %s, from %s" % (" ".join(parts), date, os.path.normpath(root))
