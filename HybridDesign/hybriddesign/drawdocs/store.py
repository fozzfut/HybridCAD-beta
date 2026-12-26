# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Where the documents of a project live: the folder DrawDocs beside its main file."""
import hashlib
import os
import re

from hybriddesign import review_box
from hybriddesign.drawdocs import standards

FOLDER = "DrawDocs"
PRODUCT = "product.json"
SHEETS = "sheets"
FORMAT = "hd-sheet/1"
TR_DEFAULT = ["Неуказанные предельные отклонения размеров: H14, h14, ±IT14/2."]

ROLES = ("Разраб.", "Пров.", "Т. контр.", "Н. контр.", "Утв.")

OF_PART = ("designation", "name", "material", "density", "tr", "ver", "tolerances")
OF_PROJECT = ("org", "signs", "date")


def folder_of(main_file):
    return os.path.join(os.path.dirname(os.path.abspath(main_file)), FOLDER)


def leaf_of(file, name):
    return "%s#%s" % (os.path.splitext(os.path.basename(file))[0], name)


def split_label(label):
    label = (label or "").strip()
    m = re.match(r"^([^\s_]*\d[^\s_]*[.\-][^\s_]*|[^\s_]+[.\-][^\s_]*\d[^\s_]*)[\s_]+(\S.*)$", label)
    if m:
        return m.group(1), m.group(2)
    return (label, "") if re.match(r"^(?!v\d)[^\s_]*\d[.\-]\w*\d[^\s_]*$", label, re.I) else ("", label)


def title_of(labels):
    rows = [split_label(x) for x in ([labels] if isinstance(labels, str) else labels)]
    designation, name = next((row for row in rows if row[0]), ("", ""))
    if not name:
        names = [row[1] for row in rows if row[1]]
        name = next((x for x in names if not _GIVEN.match(x)), names[0] if names else "")
    return designation, name


_GIVEN = re.compile(r"^(?:Body|Part|Component|Assembly|Solid|Unnamed|Тело|Деталь|Компонент|Сборка)[ _]?\d*$", re.I)


class Project(object):
    def __init__(self, main_file):
        self.main = os.path.abspath(main_file)
        self.folder = folder_of(main_file)
        self.product = self._load()

    def _load(self):
        path = os.path.join(self.folder, PRODUCT)
        data = review_box.read_json(path) if os.path.isfile(path) else {}
        data.setdefault("schema_version", 1)
        data.setdefault("product", {"designation": "", "name": os.path.splitext(os.path.basename(self.main))[0]})
        data.setdefault("options", {})
        data.setdefault("items", [])
        data.setdefault("texts", {})
        return data

    def relative(self, file):
        try:
            return os.path.relpath(os.path.abspath(file), os.path.dirname(self.main)).replace("\\", "/")
        except ValueError:
            return os.path.abspath(file).replace("\\", "/")

    def absolute(self, relative):
        return os.path.normpath(os.path.join(os.path.dirname(self.main), relative))

    def item(self, file, name, uid=""):
        rel = os.path.normcase(self.relative(file))
        rows = [it for it in self.product["items"] if (it.get("leaf") or "").rpartition("#")[2] == name]
        for it in rows:
            if os.path.normcase(it.get("file") or "") == rel:
                return it
        return next((it for it in rows if uid and it.get("uid") == uid
                     and not os.path.isfile(self.absolute(it.get("file") or ""))), None)

    @property
    def standard(self):
        return standards.get(self.product["options"].get("standard")).key

    def set_standard(self, key):
        self.product["options"]["standard"] = key
        self._write(os.path.join(self.folder, PRODUCT), self.product)

    def card(self, file, name, label="", uid="", material=None, company=None, standard=None):
        o = self.product["options"]
        if "org" not in o:
            o = dict(company or {}, **o)
        it = self.item(file, name, uid) or {}
        designation, title = title_of(label)
        texts = [line for key in _list(it.get("tr")) for line in _list(self.product["texts"].get(key))]
        card = {"designation": it.get("designation", designation), "name": it.get("name", title),
                "material": it.get("material", (material or {}).get("name", "")),
                "density": it.get("density", (material or {}).get("density")),
                "technology": it.get("technology"), "ra": it.get("ra", "Ra 3,2"), "ver": it.get("ver", ""),
                "tr": texts if "tr" in it else list(TR_DEFAULT), "org": o.get("org", ""), "lit": o.get("lit", ""),
                "date": o.get("date", ""), "signs": dict(o.get("signatures") or {})}
        if standard in (None, standards.DEFAULT):
            return card
        return {**standards.get(standard).propose(card), **o.get(standard, {}), **it.get(standard, {})}

    def save_card(self, file, name, card, label="", uid="", material=None, company=None, standard=None):
        own = None
        if standard not in (None, standards.DEFAULT):
            base = dict(self.card(file, name, label, uid, material, company), ra=card["ra"])
            proposed, own, card = standards.get(standard).propose(base), card, base
        it = self.item(file, name, uid)
        if it is None:
            it = {"kind": "part"}
            self.product["items"].append(it)
        it.update(leaf=leaf_of(file, name), file=self.relative(file), uid=uid, designation=card["designation"], name=card["name"],
                  material=card["material"], ra=card["ra"], ver=card["ver"])
        for key in ("density", "technology"):
            if card.get(key):
                it[key] = card[key]
            else:
                it.pop(key, None)
        key = "tr:" + it["leaf"]
        it["tr"] = [key]
        self.product["texts"][key] = list(card["tr"])
        options = self.product["options"]
        options.setdefault("standard", standard or standards.DEFAULT)
        options.update(org=card["org"], lit=card["lit"], date=card["date"], signatures=dict(card["signs"]))
        if own is not None:
            for place, fields in ((it, OF_PART), (options, OF_PROJECT)):
                place[standard] = {k: own[k] for k in fields if own.get(k) != proposed.get(k)}
        self._write(os.path.join(self.folder, PRODUCT), self.product)

    def sheet_path(self, file, name, standard=None):
        rel = self.relative(file)
        stem = re.sub(r'[<>:"/\\|?*\s]+', "_", "%s.%s" % (os.path.splitext(os.path.basename(file))[0], name))
        if os.path.dirname(rel) not in ("", "."):
            stem += "." + hashlib.sha1(rel.encode("utf-8")).hexdigest()[:6]
        if standard not in (None, standards.DEFAULT):
            stem += "." + standard
        return os.path.join(self.folder, SHEETS, stem + ".json")

    def load_sheet(self, file, name, standard=None):
        path = self.sheet_path(file, name, standard)
        if not os.path.isfile(path):
            return None
        sheet = review_box.read_json(path)
        return sheet if sheet.get("format") == FORMAT else None

    def save_sheet(self, file, name, sheet):
        path = self.sheet_path(file, name, (sheet.get("options") or {}).get("standard"))
        self._write(path, dict(sheet, format=FORMAT, part=dict(sheet.get("part") or {}, file=self.relative(file), object=name)))
        return path

    @staticmethod
    def _write(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        review_box.write_json(path, data)


def _list(value):
    return [value] if isinstance(value, str) else list(value or [])
