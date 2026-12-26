# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Not open source, read only: HybridDesign/LICENSE
"""The Qt class name of a widget, read without leaving a QMetaObject wrapper behind."""
try:
    import shiboken6 as _shiboken
except ImportError:
    try:
        import shiboken2 as _shiboken
    except ImportError:
        _shiboken = None


def class_name(obj):
    try:
        meta = obj.metaObject()
    except Exception:
        return ""
    try:
        return meta.className()
    except Exception:
        return ""
    finally:
        if _shiboken is not None:
            try:
                _shiboken.invalidate(meta)
            except Exception:
                pass
