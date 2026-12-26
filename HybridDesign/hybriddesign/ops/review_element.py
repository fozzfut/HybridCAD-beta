# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The element a remark points at, and the proof that the remark's copy of the document names it the same."""
import os
import re
import shutil

POINT_TOL = 1e-4
ELEMENT_RE = re.compile(r"^(Face|Edge|Vertex)(\d+)$")


def split(subname):
    subname = subname or ""
    try:
        import Part
        path, mapped, old = Part.splitSubname(subname)
        return path, mapped, old
    except Exception:
        pass
    parts = subname.split(".")
    old = parts[-1]
    mapped = ""
    head = parts[:-1]
    if head and head[-1].startswith(";"):
        mapped = head.pop()
    return ".".join(head) + ("." if head else ""), mapped, old


def element_of(subname):
    old = split(subname)[2]
    return old if ELEMENT_RE.match(old or "") else ""


def object_path(subname):
    if not element_of(subname):
        return subname or ""
    return split(subname)[0]


def short_subname(subname):
    element = element_of(subname)
    return object_path(subname) + element if element else (subname or "")


def owner_of(top, subname):
    path = object_path(subname)
    obj = top
    if path:
        try:
            found = top.getSubObject(path, retType=1)
            if isinstance(found, tuple):
                found = found[0]
            if found is not None:
                obj = found
        except Exception:
            obj = top
    try:
        linked = obj.getLinkedObject(True)
        if linked is not None:
            obj = linked
    except Exception:
        pass
    return obj, obj.Document


def local_shape(obj):
    import Part
    try:
        shape = Part.getShape(obj, "", needSubElement=False, transform=False)
    except Exception:
        shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return None
    return shape


def _pt(v):
    return [round(float(v.x), 7), round(float(v.y), 7), round(float(v.z), 7)]


def _type(geom):
    try:
        return str(geom.TypeId).rsplit("::", 1)[-1]
    except Exception:
        return "?"


def signature(element):
    st = element.ShapeType
    if st == "Vertex":
        return {"type": "Vertex", "point": _pt(element.Point)}
    if st == "Edge":
        out = {"type": "Edge", "length": round(float(element.Length), 7)}
        try:
            out["curve"] = _type(element.Curve)
        except Exception:
            out["curve"] = "?"
        try:
            out["center"] = _pt(element.CenterOfMass)
        except Exception:
            out["center"] = _pt(element.valueAt((element.FirstParameter + element.LastParameter) / 2.0))
        ends = [_pt(element.valueAt(element.FirstParameter)), _pt(element.valueAt(element.LastParameter))]
        out["ends"] = sorted(ends)
        try:
            if out["curve"] == "GeomCircle":
                out["radius"] = round(float(element.Curve.Radius), 7)
                out["axis"] = _pt(element.Curve.Axis)
        except Exception:
            pass
        return out
    if st == "Face":
        out = {"type": "Face", "area": round(float(element.Area), 7), "perimeter": round(float(element.Length), 7)}
        try:
            surface = element.Surface
            out["surface"] = _type(surface)
        except Exception:
            surface = None
            out["surface"] = "?"
        try:
            out["center"] = _pt(element.CenterOfMass)
        except Exception:
            pass
        try:
            u0, u1, v0, v1 = element.ParameterRange
            out["normal"] = _pt(element.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0))
        except Exception:
            pass
        try:
            if surface is not None and hasattr(surface, "Axis") and out["surface"] != "GeomPlane":
                out["axis"] = _pt(surface.Axis)
            if surface is not None and hasattr(surface, "Radius"):
                out["radius"] = round(float(surface.Radius), 7)
        except Exception:
            pass
        return out
    return {"type": st}


def signature_of(shape, name):
    try:
        return signature(shape.getElement(name))
    except Exception:
        return None


def _close_pt(a, b, tol):
    return a is not None and b is not None and all(abs(x - y) <= tol for x, y in zip(a, b))


def _parallel(a, b, tol):
    if a is None or b is None:
        return False
    return _close_pt(a, b, tol) or _close_pt(a, [-x for x in b], tol)


def same(a, b, tol=POINT_TOL):
    if not a or not b or a.get("type") != b.get("type"):
        return False
    kind = a["type"]
    if kind == "Vertex":
        return _close_pt(a["point"], b["point"], tol)
    if kind == "Edge":
        if a.get("curve") != b.get("curve") or abs(a["length"] - b["length"]) > tol:
            return False
        if not _close_pt(a.get("center"), b.get("center"), tol):
            return False
        return all(_close_pt(p, q, tol) for p, q in zip(a["ends"], b["ends"]))
    if kind == "Face":
        if a.get("surface") != b.get("surface"):
            return False
        if abs(a["area"] - b["area"]) > tol * max(1.0, a.get("perimeter", 1.0)):
            return False
        if abs(a.get("perimeter", 0.0) - b.get("perimeter", 0.0)) > tol * 8:
            return False
        if "center" in a and not _close_pt(a["center"], b.get("center"), tol):
            return False
        if a.get("surface") == "GeomPlane" and "normal" in a and not _close_pt(a["normal"], b.get("normal"), tol):
            return False
        if "axis" in a and not _parallel(a["axis"], b.get("axis"), tol):
            return False
        return True
    return False


def find(shape, sig, tol=POINT_TOL):
    kind = (sig or {}).get("type")
    lists = {"Face": "Faces", "Edge": "Edges", "Vertex": "Vertexes"}
    if kind not in lists:
        return []
    out = []
    for i, element in enumerate(getattr(shape, lists[kind]), 1):
        try:
            if same(sig, signature(element), tol):
                out.append("%s%d" % (kind, i))
        except Exception:
            continue
    return out


def compare(shape, name, sig, tol=POINT_TOL):
    here = signature_of(shape, name)
    if here is not None and same(sig, here, tol):
        return {"element_check": "ok", "selected_name": name, "name_in_copy": name}
    found = find(shape, sig, tol)
    out = {"selected_name": name, "signature_in_copy": here}
    if found:
        out.update(element_check="renamed", name_in_copy=found[0])
        if len(found) > 1:
            out["candidates_in_copy"] = found
        out["warning"] = ("the copy names the selected %s %s, not %s" % (sig.get("type", "element").lower(),
                                                                        found[0], name))
    else:
        out.update(element_check="missing", name_in_copy=None,
                   warning="no element of the copy matches the selected %s %s" % (sig.get("type", "element").lower(),
                                                                                  name))
    return out


def doc_files(doc):
    docs = [doc]
    try:
        for other in doc.getDependentDocuments(True):
            if other is not doc and all(other is not d for d in docs):
                docs.append(other)
    except Exception:
        pass
    return docs


def layout(docs):
    saved = [d for d in docs if getattr(d, "FileName", "")]
    common = None
    if saved:
        try:
            common = os.path.commonpath([os.path.dirname(os.path.abspath(d.FileName)) for d in saved])
        except ValueError:
            common = os.path.dirname(os.path.abspath(saved[0].FileName))
    out = {}
    for d in docs:
        if not getattr(d, "FileName", ""):
            out[d.Name] = "unsaved/%s.FCStd" % d.Name
            continue
        try:
            rel = os.path.relpath(os.path.abspath(d.FileName), common)
        except ValueError:
            rel = ".."
        if rel.startswith(".."):
            rel = "other/" + os.path.basename(d.FileName)
        out[d.Name] = rel.replace("\\", "/")
    return out


COPY_COMPRESSION = 1
_DOC_PREFS = "User parameter:BaseApp/Preferences/Document"


class copy_compression(object):
    def __init__(self, level=COPY_COMPRESSION):
        self.level = level
        self.restore = None

    def __enter__(self):
        import FreeCAD as App
        grp = App.ParamGet(_DOC_PREFS)
        had = "CompressionLevel" in grp.GetInts()
        old = grp.GetInt("CompressionLevel")
        if had and old <= self.level:
            return self
        self.restore = (grp, had, old)
        grp.SetInt("CompressionLevel", self.level)
        return self

    def __exit__(self, *exc):
        if self.restore is not None:
            grp, had, old = self.restore
            if had:
                grp.SetInt("CompressionLevel", old)
            else:
                grp.RemInt("CompressionLevel")
            self.restore = None
        return False


def write_copy(doc, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    path = getattr(doc, "FileName", "")
    modified = _modified(doc)
    if path and os.path.isfile(path) and (getattr(doc, "Partial", False) or not modified):
        shutil.copy2(path, dest)
        return "file"
    if getattr(doc, "Partial", False):
        raise RuntimeError("%s is partly loaded and has no file to copy" % doc.Label)
    with copy_compression():
        doc.saveCopy(dest.replace("\\", "/"))
    if not os.path.isfile(dest):
        raise RuntimeError("saveCopy of %s wrote nothing" % doc.Label)
    return "saveCopy"


def _modified(doc):
    try:
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc.Name)
        if gdoc is not None:
            return bool(gdoc.Modified)
    except Exception:
        pass
    try:
        return bool(doc.isTouched())
    except Exception:
        return True


def copy_documents(docs, root):
    import FreeCAD as App
    wanted = []
    for d in docs:
        for other in doc_files(d):
            if all(other is not w for w in wanted):
                wanted.append(other)
    places = layout(wanted)
    done, failed = {}, {}
    for d in wanted:
        rel = places[d.Name]
        dest = os.path.join(root, *rel.split("/"))
        try:
            how = write_copy(d, dest)
            done[d.Name] = {"path": "docs/" + rel, "how": how, "label": d.Label,
                            "file_name": os.path.basename(getattr(d, "FileName", "") or "")}
        except Exception as exc:
            failed[d.Name] = "%s: %s" % (type(exc).__name__, exc)
            App.Console.PrintLog("[HD] review: no copy of %s: %s\n" % (d.Label, exc))
    return done, failed


def check_in_copy(copy_path, object_name, name, sig, tol=POINT_TOL):
    import FreeCAD as App
    from hybriddesign import main_thread
    before = set(App.listDocuments())
    opened = None
    try:
        try:
            with main_thread.opening_for_hd():
                opened = App.openDocument(copy_path.replace("\\", "/"), hidden=True)
        except Exception as exc:
            return {"element_check": "not_checked", "reason": "the copy did not open: %s" % exc}
        obj = opened.getObject(object_name)
        if obj is None:
            return {"element_check": "missing", "selected_name": name, "name_in_copy": None,
                    "warning": "the copy has no object %s" % object_name}
        shape = local_shape(obj)
        if shape is None:
            return {"element_check": "not_checked", "reason": "%s has no shape in the copy" % object_name}
        return compare(shape, name, sig, tol)
    finally:
        for doc_name in [n for n in App.listDocuments() if n not in before]:
            try:
                App.closeDocument(doc_name)
            except Exception as exc:
                App.Console.PrintLog("[HD] review: could not close the copy %s: %s\n" % (doc_name, exc))
