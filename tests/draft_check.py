"""Check a comparison-settings draft against the format ArcanaDiff reads
(``arcanadiff-template-compare/1``) and against the template it was drafted from: only defined
keys, valid paths, and every path, key field, and enum present in the template."""

from __future__ import annotations

import re
from fnmatch import fnmatchcase

import yaml

from ksygen.ksy_reader import KsyItem, KsyType, find_enum, read

TOP_KEYS = ("schema", "keys", "ignore", "tolerance", "display")  # ksygen never writes "arrays"
FORMATS = {"hex", "decimal", "binary", "enum", "flags", "duration", "unixTime"}
SEGMENT = r"\.(?:[a-z*?][a-z0-9_*?]*)(?:\[\*\])?"
PATH_RE = re.compile(rf"^(?:\$|\*\*)(?:{SEGMENT})+$")


def problems(draft: str, ksy: str) -> list[str]:
    root = read(ksy, "template.ksy").root
    doc = yaml.safe_load(draft)
    found: list[str] = []
    if not isinstance(doc, dict) or list(doc)[:1] != ["schema"]:
        return ["the draft is not a mapping that starts with schema"]
    if doc["schema"] != "arcanadiff-template-compare/1":
        found.append(f"schema {doc['schema']!r}")
    found += [f"unknown key {k!r}" for k in doc if k not in TOP_KEYS]
    for entry in doc.get("keys", []):
        found += _keys(root, entry, {"path", "fields"})
    for path in doc.get("ignore", []):
        found += _path(root, path)
    for entry in doc.get("tolerance", []):
        found += _entry(root, entry, {"path", "absolute"})
        absolute = entry.get("absolute")
        if not isinstance(absolute, (int, float)) or isinstance(absolute, bool) or absolute < 0:
            found.append(f"tolerance {entry}: absolute is not a number of 0 or more")
    for entry in doc.get("display", []):
        found += _entry(root, entry, {"path", "format", "enum"})
        if entry.get("format") not in FORMATS:
            found.append(f"display {entry}: format")
        if entry.get("format") == "flags":
            enum = entry.get("enum")
            if not isinstance(enum, str) or find_enum(root, enum) is None:
                found.append(f"display {entry}: enum {enum!r} is not in the template")
    return found


def _entry(root: KsyType, entry: object, allowed: set[str]) -> list[str]:
    if not isinstance(entry, dict) or "path" not in entry or not set(entry) <= allowed:
        return [f"entry {entry!r}: keys"]
    return _path(root, entry["path"])


def _keys(root: KsyType, entry: object, allowed: set[str]) -> list[str]:
    found = _entry(root, entry, allowed)
    if found:
        return found
    assert isinstance(entry, dict)
    path, fields = entry["path"], entry.get("fields")
    if not path.endswith("[*]"):
        return [f"key {path}: does not name array items"]
    if not isinstance(fields, list) or not fields or not all(isinstance(f, str) for f in fields):
        return [f"key {path}: fields"]
    elements = [i.user_type for i in _items(root, path) if i.user_type is not None]
    return [
        f"key {path}: field {f} is not in its items"
        for f in fields
        for element in elements
        if not _has_field(element, f)
    ]


def _path(root: KsyType, path: object) -> list[str]:
    if not isinstance(path, str) or not PATH_RE.match(path):
        return [f"path {path!r} is not valid"]
    if not _items(root, path):
        return [f"path {path} matches nothing in the template"]
    return []


def _items(root: KsyType, path: str) -> list[KsyItem]:
    """The items a path names (a ``**.<pattern>`` path: any reachable item with that id)."""
    segments = re.findall(SEGMENT, path)
    if path.startswith("**"):
        last = segments[-1][1:]
        name, elements = last.removesuffix("[*]"), last.endswith("[*]")
        return [
            item
            for ty in _reachable(root)
            for item in ty.seq
            if fnmatchcase(item.id, name) and (item.repeated or not elements)
        ]
    at: KsyType | None = root
    item: KsyItem | None = None
    for segment in segments:
        name, elements = segment[1:].removesuffix("[*]"), segment.endswith("[*]")
        if at is None:
            return []
        item = next((i for i in at.seq if i.id == name), None)
        if item is None or (elements and not item.repeated):
            return []
        at = item.user_type
    return [] if item is None else [item]


def _has_field(ty: KsyType, dotted: str) -> bool:
    at: KsyType | None = ty
    for part in dotted.split("."):
        item = None if at is None else next((i for i in at.seq if i.id == part), None)
        if item is None:
            return False
        at = item.user_type
    return True


def _reachable(root: KsyType) -> list[KsyType]:
    seen = [root]
    for ty in seen:
        for item in ty.seq:
            if item.user_type is not None and item.user_type not in seen:
                seen.append(item.user_type)
    return seen
