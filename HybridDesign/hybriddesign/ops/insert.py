# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Insert Derive (a link to another file) and Canvas (a picture on a face)."""
import os
import re
import struct

import FreeCAD as App

from hybriddesign import HDError, log
from hybriddesign.ops import context, geometry, refs

SKIP_TYPES = ("App::Origin", "App::Plane", "App::Line", "App::VarSet",
              "Image::ImagePlane", "Spreadsheet::Sheet")


def is_service_group(obj):
    if obj is None:
        return False
    if context.is_container(obj) or context.is_body(obj):
        return False
    try:
        return obj.isDerivedFrom("App::DocumentObjectGroup")
    except Exception:
        return False


def top_candidates(doc):
    return [o for o in doc.Objects
            if context.parent_container(o) is None
            and o.TypeId not in SKIP_TYPES and not is_service_group(o)]


def same_file(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def open_source(path):
    if not path or not os.path.isfile(path):
        raise HDError("File not found: %s" % path, "Pick an existing FreeCAD file")
    for d in App.listDocuments().values():
        if d.FileName and same_file(d.FileName, path):
            return d
    from hybriddesign import main_thread
    try:
        with main_thread.opening_for_hd():
            return App.openDocument(path, True)
    except Exception as exc:
        raise HDError("Could not open %s: %s" % (path, exc))


def top_object(source_doc):
    root = context.find_root(source_doc)
    if root is not None:
        return root
    tops = top_candidates(source_doc)
    for type_id in (context.PART_TYPE, context.BODY_TYPE):
        for o in tops:
            if o.TypeId == type_id:
                return o
    for o in tops:
        if hasattr(o, "Shape") and not refs.is_auto_reference(o):
            return o
    raise HDError("Nothing to derive in %s" % source_doc.Label, "The file has no body, component or shape")


def _stands_in(container, source):
    return any(o.Document.Name == container.Document.Name and o.Name == container.Name
               for o in [source] + list(source.OutListRecursive))


_GIVEN = re.compile(r"(Assembly|Component|Part|Body)\d*$")


def _own_label(source_obj):
    doc = source_obj.Document
    if _GIVEN.match(source_obj.Label) and (
            source_obj is top_object(doc) or [o for o in doc.Objects if context.is_body(o)] == [source_obj]):
        return doc.Label
    return source_obj.Label


def insert_derive(doc, source, *, component=None, name=None):
    if isinstance(source, str):
        source_obj = top_object(open_source(source))
    else:
        source_obj = source
    if source_obj is None or not hasattr(source_obj, "Document"):
        raise HDError("Insert Derive needs an object or a file path")
    if source_obj.Document is doc:
        raise HDError("Insert Derive links objects from another file", "Use the tree to reuse objects of this design")
    if not source_obj.Document.FileName:
        raise HDError("The source file must be saved before linking %s" % source_obj.Label,
                      "Save the source design, then repeat")
    if not doc.FileName:
        raise HDError("This design must be saved before linking %s" % source_obj.Label,
                      "Save this design, then repeat")
    container = component if component is not None else context.active_component(doc)
    if _stands_in(container, source_obj):
        raise HDError("%s shows %s itself: a component cannot stand inside itself" % (source_obj.Label, container.Label),
                      "Insert a part that does not show this design")
    label = name or _own_label(source_obj)
    if name is None and any(o.Label == label for o in doc.Objects):
        label = context.next_name(doc, label)
    link = container.newObject("App::Link", "Link")
    try:
        link.LinkedObject = source_obj
    except Exception as exc:
        doc.removeObject(link.Name)
        raise HDError("Could not link %s: %s" % (source_obj.Label, exc), "Save both files, then repeat")
    link.Label = label
    doc.recompute()
    log("insert derive %s <- %s (%s)" % (link.Label, source_obj.Label, os.path.basename(source_obj.Document.FileName)))
    return link


def image_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
        w, h = struct.unpack(">II", head[16:24])
        return (w, h) if w and h else None
    return None


def outward_normal(face):
    u, v = face.Surface.parameter(face.CenterOfMass)
    return App.Vector(face.normalAt(u, v)).normalize()


def plane_placement(plane_ref):
    obj, sub = plane_ref if isinstance(plane_ref, (tuple, list)) else (plane_ref, "")
    if sub:
        obj, subs = refs.normalize(obj, [sub])
        face = geometry.global_shape(obj, subs[0])
        if face.ShapeType != "Face":
            raise HDError("%s of %s is not a face" % (subs[0], obj.Label), "Pick a flat face or a plane")
        if not geometry.is_planar(face):
            raise HDError("%s of %s is not flat" % (subs[0], obj.Label), "Pick a flat face or a plane")
        return App.Placement(face.CenterOfMass, App.Rotation(App.Vector(0, 0, 1), outward_normal(face)))
    return geometry.global_placement(obj)


def canvas(doc, path, plane_ref=None, *, width=None, name=None, component=None):
    if not path or not os.path.isfile(path):
        raise HDError("Image not found: %s" % path, "Pick an existing image file")
    container = component if component is not None else context.active_component(doc)
    world = plane_placement(plane_ref) if plane_ref is not None else App.Placement()
    label = name or context.next_label(doc, "Canvas")
    img = container.newObject("Image::ImagePlane", "Canvas")
    img.Label = label
    img.ImageFile = path
    img.Placement = geometry.global_placement(container).inverse() * world
    if width:
        size = image_size(path)
        ratio = float(size[1]) / float(size[0]) if size else (img.YSize.Value / img.XSize.Value if img.XSize.Value else 1.0)
        img.XSize = float(width)
        img.YSize = float(width) * ratio
    doc.recompute([img])
    log("canvas %s <- %s" % (label, os.path.basename(path)))
    return img
