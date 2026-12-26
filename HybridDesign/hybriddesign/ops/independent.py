# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Where an independent copy of a part file goes, and what it is called."""
import os
import re

PARTS_FOLDER = "%s parts"


def norm(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def inside(path, folder):
    try:
        rel = os.path.relpath(norm(path), norm(folder))
    except ValueError:
        return False
    return rel != os.curdir and not rel.startswith(os.pardir + os.sep) and rel != os.pardir


def copy_folder(original_file, assembly_file):
    asm_folder = os.path.dirname(os.path.abspath(assembly_file))
    if inside(original_file, asm_folder):
        return os.path.dirname(os.path.abspath(original_file))
    stem = os.path.splitext(os.path.basename(assembly_file))[0]
    return os.path.join(asm_folder, PARTS_FOLDER % stem)


def free_name(folder, original_file, taken=()):
    stem, ext = os.path.splitext(os.path.basename(original_file))
    ext = ext or ".FCStd"
    n = 2
    used = set(norm(p) for p in taken)
    while True:
        path = os.path.join(folder, "%s_%d%s" % (stem, n, ext))
        if not os.path.exists(path) and norm(path) not in used:
            return path
        n += 1


def copy_label(label, taken=()):
    m = re.match(r"^(.*) \((\d+)\)$", label or "")
    stem, n = (m.group(1), int(m.group(2)) + 1) if m else (label, 2)
    taken = set(taken)
    while "%s (%d)" % (stem, n) in taken:
        n += 1
    return "%s (%d)" % (stem, n)


THUMBNAIL = "thumbnails/Thumbnail.png"
_XLINK = re.compile(r'(<XLink file=")([^"]*)(")')
_ENTITIES = (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;"), ("'", "&apos;"))


def _unescape(value):
    for raw, ent in reversed(_ENTITIES):
        value = value.replace(ent, raw)
    return value


def _escape(value):
    for raw, ent in _ENTITIES:
        value = value.replace(raw, ent)
    return value


def rebase(value, src_folder, dst_folder):
    if not value or value.startswith(("http://", "https://")) or os.path.isabs(value):
        return value
    target = os.path.normpath(os.path.join(src_folder, value))
    try:
        return os.path.relpath(target, dst_folder).replace("\\", "/")
    except ValueError:
        return target.replace("\\", "/")


def _object_block(xml, name):
    data = xml.find("<ObjectData")
    if data < 0:
        return None
    m = re.compile(r'<Object name="%s"[ >]' % re.escape(_escape(name))).search(xml, data)
    if m is None:
        return None
    end = xml.find("</Object>", m.end())
    return (m.start(), end) if end >= 0 else None


def _first_value(xml, prop, tag, new_value):
    m = re.compile(r'(<Property name="%s"[^>]*>\s*<%s value=")([^"]*)(")' % (prop, tag)).search(xml)
    if m is None or m.start() > max(xml.find("<Objects"), 0) > 0:
        return xml
    return xml[:m.start(2)] + _escape(new_value) + xml[m.end(2):]


def empty_view_data(path):
    import zipfile
    with zipfile.ZipFile(path) as z:
        return [i.filename for i in z.infolist()
                if i.file_size == 0 and i.filename.startswith(("ShapeAppearance", "LineColorArray", "PointColorArray",
                                                                "DiffuseColor"))]


def thumbnail_empty(path):
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            return any(i.filename == THUMBNAIL and i.file_size == 0 for i in z.infolist())
    except (OSError, zipfile.BadZipFile):
        return False


SOURCE_FILE = "HybridDesign.SourceFile"
SOURCE_UID = "HybridDesign.SourceUid"
_META = re.compile(r'<Property name="Meta" type="App::PropertyMap"[^>]*>\s*<Map count="(\d+)">(.*?)</Map>', re.S)
_ITEM = re.compile(r'<Item key="([^"]*)" value="([^"]*)"/>')


def source_items(copy_path, source_file, source_uid):
    rel = ""
    if source_file:
        try:
            rel = os.path.relpath(os.path.abspath(source_file),
                                  os.path.dirname(os.path.abspath(copy_path))).replace("\\", "/")
        except ValueError:
            rel = os.path.abspath(source_file).replace("\\", "/")
    return {SOURCE_FILE: rel, SOURCE_UID: source_uid or ""}


def document_meta(xml):
    m = _META.search(xml)
    if m is None or m.start() > max(xml.find("<Objects"), 0) > 0:
        return {}
    return {_unescape(k): _unescape(v) for k, v in _ITEM.findall(m.group(2))}


def set_meta(xml, items):
    m = _META.search(xml)
    if m is not None and not (m.start() > max(xml.find("<Objects"), 0) > 0):
        values = {_unescape(k): _unescape(v) for k, v in _ITEM.findall(m.group(2))}
        values.update(items)
        body = "".join('\n<Item key="%s" value="%s"/>' % (_escape(k), _escape(v)) for k, v in sorted(values.items()))
        new = m.group(0)[:m.start(1) - m.start(0)] + str(len(values)) + '">' + body + "\n</Map>"
        return xml[:m.start()] + new + xml[m.end():]
    head = re.compile(r'<Properties Count="(\d+)"[^>]*>').search(xml)
    if head is None:
        raise ValueError("Document.xml has no document properties")
    body = "".join('\n<Item key="%s" value="%s"/>' % (_escape(k), _escape(v)) for k, v in sorted(items.items()))
    prop = '\n<Property name="Meta" type="App::PropertyMap">\n<Map count="%d">%s\n</Map>\n</Property>' % (
        len(items), body)
    count = str(int(head.group(1)) + 1)
    return xml[:head.start(1)] + count + xml[head.end(1):head.end()] + prop + xml[head.end():]


def rewrite(path, src_folder=None, links=None, label=None, thumbnail=None, uid=None, source=None):
    import uuid
    import zipfile
    dst_folder = os.path.dirname(os.path.abspath(path))
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        names = set(i.filename for i in infos)
        xml = z.read("Document.xml").decode("utf-8")
        empty_thumbnail = THUMBNAIL in names and z.getinfo(THUMBNAIL).file_size == 0
    if src_folder and norm(src_folder) != norm(dst_folder):
        xml = _XLINK.sub(lambda m: m.group(1) + _escape(rebase(_unescape(m.group(2)), src_folder, dst_folder))
                         + m.group(3), xml)
    for name, target in (links or {}).items():
        span = _object_block(xml, name)
        if span is None:
            raise ValueError("object %s not found in %s" % (name, os.path.basename(path)))
        block = xml[span[0]:span[1]]
        prop = block.find('<Property name="LinkedObject"')
        m = _XLINK.search(block, prop) if prop >= 0 else None
        if m is None:
            raise ValueError("%s in %s has no linked object" % (name, os.path.basename(path)))
        rel = os.path.relpath(os.path.abspath(target), dst_folder).replace("\\", "/")
        block = block[:m.start(2)] + _escape(rel) + block[m.end(2):]
        xml = xml[:span[0]] + block + xml[span[1]:]
    if label is not None:
        xml = _first_value(xml, "Label", "String", label)
        xml = _first_value(xml, "Uid", "Uuid", uid or str(uuid.uuid4()))
    if source is not None:
        xml = set_meta(xml, source_items(path, source[0], source[1]))
    data = {"Document.xml": xml.encode("utf-8")}
    if thumbnail and empty_thumbnail:
        data[THUMBNAIL] = thumbnail
    tmp = path + ".hd-rewrite"
    try:
        with open(path, "rb") as source, zipfile.ZipFile(tmp, "w") as out:
            for info in infos:
                if info.filename in data:
                    out.writestr(info, data[info.filename], compress_type=info.compress_type)
                else:
                    _copy_raw(source, info, out)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _copy_raw(source, info, out):
    import copy
    import struct
    import zipfile
    source.seek(info.header_offset)
    head = source.read(30)
    if head[:4] != b"PK\x03\x04":
        raise zipfile.BadZipFile("no local header for %s" % info.filename)
    name_len, extra_len = struct.unpack("<HH", head[26:30])
    source.seek(info.header_offset + 30 + name_len + extra_len)
    raw = source.read(info.compress_size)
    if len(raw) != info.compress_size:
        raise zipfile.BadZipFile("%s is cut short" % info.filename)
    entry = copy.copy(info)
    entry.flag_bits = info.flag_bits & ~0x08
    out.fp.seek(out.start_dir)
    entry.header_offset = out.fp.tell()
    out.fp.write(entry.FileHeader())
    out.fp.write(raw)
    out.start_dir = out.fp.tell()
    out.filelist.append(entry)
    out.NameToInfo[entry.filename] = entry
    out._didModify = True
