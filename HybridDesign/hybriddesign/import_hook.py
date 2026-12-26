# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Every STEP, IGES or BREP import becomes healed HybridDesign bodies right away (ops.imports), while the add-on is loaded."""
import importlib
import os

import FreeCAD as App

EXTENSIONS = (".step", ".stp", ".stpz", ".iges", ".igs", ".brep", ".brp")
MODULES = (("ImportGui", ("insert", "open")), ("Import", ("insert", "open")), ("Part", ("insert", "open")))
_busy = [False]


def _log(text):
    App.Console.PrintLog("[HD] %s\n" % text)


def _wanted(path):
    return isinstance(path, str) and path.lower().endswith(EXTENSIONS)


def _document(doc_name):
    if doc_name:
        try:
            for doc in App.listDocuments().values():
                if doc.Name == doc_name or doc.Label == doc_name:
                    return doc
        except Exception:
            pass
        return None
    return App.ActiveDocument


def _convert(doc, objects, path, shown):
    from hybriddesign.ops import imports
    try:
        try:
            from hybriddesign.gui import open_progress
            _current[0].stage("convert", open_progress.tr("Turning {file} into bodies").format(
                file=os.path.basename(path)))
        except Exception:
            pass
        report = imports.Report()
        report.imported = len(objects)
        report = imports.convert(doc, objects, report, shown)
        imports.announce(report, path)
        return report
    except Exception as exc:
        App.Console.PrintWarning("[HD] %s was left as it was imported: turning it into bodies failed: %s\n"
                                 % (os.path.basename(path), exc))
        return None


def _close_own(name, abort=False):
    try:
        active = App.getActiveTransaction()
        if active and active[0] == name:
            App.closeActiveTransaction(abort)
    except Exception as exc:
        _log("could not close the transaction %s: %s" % (name, exc))


def _insert(original, args, kwargs, path):
    doc_name = args[1] if len(args) > 1 else kwargs.get("docName") or kwargs.get("docname")
    doc = _document(doc_name)
    if doc is None:
        return _open(original, args, kwargs, path)
    before = set(o.Name for o in doc.Objects)
    own = App.getActiveTransaction() is None
    name = "Import %s" % os.path.basename(path)
    if own:
        doc.openTransaction(name)
    from hybriddesign.ops import imports
    try:
        with imports.unseen() as shown:
            result = original(*args, **kwargs)
    except Exception:
        if own:
            doc.abortTransaction()
            _close_own(name, True)
        raise
    try:
        _convert(doc, [o for o in doc.Objects if o.Name not in before], path, shown)
    finally:
        imports.show_rest(shown)
        if own:
            doc.commitTransaction()
            _close_own(name)
    return result


def _open(original, args, kwargs, path):
    known = set(App.listDocuments().keys())
    from hybriddesign.ops import imports
    with imports.unseen() as shown:
        result = original(*args, **kwargs)
    for name in [n for n in App.listDocuments().keys() if n not in known]:
        doc = App.getDocument(name)
        own = App.getActiveTransaction() is None
        if own:
            doc.openTransaction("Convert Imports to Bodies")
        try:
            _convert(doc, list(doc.Objects), path, shown)
        finally:
            imports.show_rest(shown)
            if own:
                doc.commitTransaction()
                _close_own("Convert Imports to Bodies")
    return result


class _NoSession(object):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stage(self, code, text):
        pass


_current = [_NoSession()]


def _session(path):
    try:
        from hybriddesign.ops import imports
        from hybriddesign.gui import open_progress
        return open_progress.import_session(path, quality=imports.display_quality())
    except Exception as exc:
        _log("no progress window for this import: %s" % exc)
        return _NoSession()


def _hooked(original, name):
    def hooked(*args, **kwargs):
        path = args[0] if args else kwargs.get("name") or kwargs.get("filename")
        try:
            from hybriddesign.ops import imports
            active = imports.enabled()
        except Exception as exc:
            _log("import hook inactive: %s" % exc)
            active = False
        if _busy[0] or not _wanted(path):
            return original(*args, **kwargs)
        _busy[0] = True
        session = _session(path)
        try:
            with session:
                _current[0] = session
                if not active:
                    return original(*args, **kwargs)
                if name == "insert":
                    return _insert(original, args, kwargs, path)
                return _open(original, args, kwargs, path)
        finally:
            _current[0] = _NoSession()
            _busy[0] = False

    hooked.hd_import_hook = True
    hooked.hd_original = original
    hooked.__doc__ = getattr(original, "__doc__", None)
    return hooked


def install():
    done = []
    for module_name, names in MODULES:
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:
            _log("import hook: %s not available (%s)" % (module_name, exc))
            continue
        for name in names:
            original = getattr(module, name, None)
            if original is None or getattr(original, "hd_import_hook", False):
                continue
            setattr(module, name, _hooked(original, name))
            done.append("%s.%s" % (module_name, name))
    if done:
        _log("imports become bodies through %s" % ", ".join(done))
    return done


def uninstall():
    done = []
    for module_name, names in MODULES:
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        for name in names:
            current = getattr(module, name, None)
            if getattr(current, "hd_import_hook", False):
                setattr(module, name, current.hd_original)
                done.append("%s.%s" % (module_name, name))
    return done


def installed():
    try:
        import ImportGui
        return bool(getattr(ImportGui.insert, "hd_import_hook", False))
    except Exception:
        return False
