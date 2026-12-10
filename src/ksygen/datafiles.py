"""Loading and validating data files: targets, STL models, type maps, and draft name lists.

All data files are YAML read with the safe loader, at most 1 MiB, with ``schema`` as the first
key. Unknown keys, wrong types, anchors, and aliases are ``data-file`` errors with the line.
Bundled files live in ``ksygen/data``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Literal

import yaml

from ksygen.diagnostics import KsygenError, fail
from ksygen.limits import DEFAULT_LIMITS, Limits

SCHEMA_TARGET = "ksygen-target/1"
SCHEMA_STL = "ksygen-stl/1"
SCHEMA_TYPES = "ksygen-types/1"
SCHEMA_COMPARE_DRAFT = "ksygen-compare-draft/1"

StlName = Literal["msvc", "libstdc++", "libc++"]
STL_NAMES: tuple[StlName, ...] = ("msvc", "libstdc++", "libc++")
STL_FILES: dict[StlName, str] = {"msvc": "msvc", "libstdc++": "libstdcxx", "libc++": "libcxx"}

PRIMITIVES = ("u1", "u2", "u4", "u8", "s1", "s2", "s4", "s8", "f4", "f8")

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_TRIPLE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_QUALIFIED_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*$")
# STL entries: a class template in std, or one explicit specialization of it (std::vector<bool>).
_STL_KEY_RE = re.compile(r"^std::[A-Za-z_][A-Za-z0-9_]*(?:<[A-Za-z_][A-Za-z0-9_]*>)?$")
_MACRO_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(?:\((?:\.\.\.|[A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)?\))?$"
)
# Macro patterns: character classes, literals, and the quantifiers + * ? only. No groups or
# alternation, so matching an identifier cannot backtrack without end.
_MACRO_PATTERN_RE = re.compile(r"^[A-Za-z0-9_\[\]\-^+*?]+$")
_GLOB_RE = re.compile(r"^[A-Za-z0-9_.*?/\-]+$")
_SAFE_CLANG_ARG_RE = re.compile(
    r"^(?:-[fm][A-Za-z0-9_=.,+\-]+|-D[A-Za-z_][A-Za-z0-9_]*(?:=[A-Za-z0-9_.+\-]*)?|-U[A-Za-z_][A-Za-z0-9_]*)$"
)
_FORBIDDEN_CLANG_ARG_RE = re.compile(r"^-f(?:plugin|pass-plugin|load)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Safe YAML reading with line numbers


def read_limited(path: Path, limit: int, label: str, kind: str = "data file") -> str:
    """Read a UTF-8 file of at most ``limit`` bytes (a ``limit`` error past it)."""
    try:
        size = path.stat().st_size
        if size > limit:
            raise fail("limit", f"{kind} is larger than {limit} bytes", file=label)
        data = path.read_bytes()
    except OSError as exc:
        raise fail("data-file", f"cannot read {kind}: {exc.strerror or exc}", file=label) from exc
    if len(data) > limit:
        raise fail("limit", f"{kind} is larger than {limit} bytes", file=label)
    return decode_utf8(data, label, kind)


def decode_utf8(data: bytes, label: str, kind: str = "data file") -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise fail("data-file", f"{kind} is not UTF-8 (byte {exc.start})", file=label) from exc


def compose_yaml(
    text: str, label: str, *, max_depth: int = DEFAULT_LIMITS.yaml_depth, code: str = "data-file"
) -> yaml.Node:
    """Parse one YAML document into nodes. Anchors, aliases, and deep nesting are refused."""
    depth = 0
    documents = 0
    try:
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
                raise _yaml_error(code, "anchors and aliases are not allowed", label, event)
            if isinstance(event, yaml.DocumentStartEvent):
                documents += 1
                if documents > 1:
                    raise _yaml_error(code, "more than one YAML document", label, event)
            elif isinstance(event, yaml.CollectionStartEvent):
                depth += 1
                if depth > max_depth:
                    raise _yaml_error("limit", f"nested deeper than {max_depth}", label, event)
            elif isinstance(event, yaml.CollectionEndEvent):
                depth -= 1
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = mark.line + 1 if mark is not None else None
        problem = exc.problem or "invalid YAML"
        raise fail(code, f"invalid YAML: {problem}", file=label, line=line) from exc
    except yaml.YAMLError as exc:
        raise fail(code, f"invalid YAML: {exc}", file=label) from exc
    if node is None:
        raise fail(code, "the file is empty", file=label)
    return node


def _yaml_error(code: str, message: str, label: str, event: yaml.Event) -> KsygenError:
    mark = event.start_mark
    return fail(code, message, file=label, line=None if mark is None else mark.line + 1)


def line_of(node: yaml.Node) -> int:
    return int(node.start_mark.line) + 1


class Obj:
    """A YAML mapping node with typed, checked access to its keys."""

    def __init__(self, node: yaml.Node, label: str, what: str) -> None:
        self.label = label
        self.what = what
        self.node = node
        if not isinstance(node, yaml.MappingNode):
            raise self.error(f"{what} is not a mapping", node)
        self.keys: dict[str, tuple[yaml.Node, yaml.Node]] = {}
        for key_node, value_node in node.value:
            if not isinstance(key_node, yaml.ScalarNode) or key_node.tag != _STR_TAG:
                raise self.error(f"{what}: a key is not a string", key_node)
            key = str(key_node.value)
            if key in self.keys:
                raise self.error(f"{what}: duplicate key {key!r}", key_node)
            self.keys[key] = (key_node, value_node)

    def error(self, message: str, node: yaml.Node | None = None) -> KsygenError:
        where = node if node is not None else self.node
        return fail("data-file", message, file=self.label, line=line_of(where))

    def check_keys(self, allowed: Iterable[str], required: Iterable[str] = ()) -> None:
        allowed_set = set(allowed)
        for key, (key_node, _) in self.keys.items():
            if key not in allowed_set:
                raise self.error(f"{self.what}: unknown key {key!r}", key_node)
        for key in required:
            if key not in self.keys:
                raise self.error(f"{self.what}: missing key {key!r}")

    def has(self, key: str) -> bool:
        return key in self.keys

    def value(self, key: str) -> yaml.Node:
        return self.keys[key][1]

    def text(self, key: str) -> str:
        node = self.value(key)
        if not isinstance(node, yaml.ScalarNode) or node.tag != _STR_TAG:
            raise self.error(f"{self.what}: {key!r} is not a string", node)
        return str(node.value)

    def opt_text(self, key: str, default: str | None = None) -> str | None:
        return self.text(key) if self.has(key) else default

    def integer(self, key: str, minimum: int | None = None, maximum: int | None = None) -> int:
        node = self.value(key)
        if not isinstance(node, yaml.ScalarNode) or node.tag != _INT_TAG:
            raise self.error(f"{self.what}: {key!r} is not an integer", node)
        try:
            value = int(str(node.value).replace("_", ""), 0)
        except ValueError:
            raise self.error(f"{self.what}: {key!r} is not an integer", node) from None
        if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
            raise self.error(f"{self.what}: {key!r} is out of range", node)
        return value

    def boolean(self, key: str, default: bool) -> bool:
        if not self.has(key):
            return default
        node = self.value(key)
        if not isinstance(node, yaml.ScalarNode) or node.tag != _BOOL_TAG:
            raise self.error(f"{self.what}: {key!r} is not true or false", node)
        return str(node.value).lower() in ("true", "yes", "on", "y")

    def text_list(self, key: str) -> list[str]:
        if not self.has(key):
            return []
        node = self.value(key)
        if not isinstance(node, yaml.SequenceNode):
            raise self.error(f"{self.what}: {key!r} is not a list", node)
        result: list[str] = []
        for item in node.value:
            if not isinstance(item, yaml.ScalarNode) or item.tag != _STR_TAG:
                raise self.error(f"{self.what}: {key!r} has an item that is not a string", item)
            result.append(str(item.value))
        return result

    def sub(self, key: str, what: str) -> Obj:
        return Obj(self.value(key), self.label, what)

    def items(self, key: str, what: str) -> Iterator[tuple[str, yaml.Node, yaml.Node]]:
        """The entries of a mapping under ``key``: (name, key node, value node)."""
        sub = Obj(self.value(key), self.label, what)
        for name, (key_node, value_node) in sub.keys.items():
            yield name, key_node, value_node

    def node_list(self, key: str) -> list[yaml.Node]:
        node = self.value(key)
        if not isinstance(node, yaml.SequenceNode):
            raise self.error(f"{self.what}: {key!r} is not a list", node)
        return list(node.value)


_STR_TAG = "tag:yaml.org,2002:str"
_INT_TAG = "tag:yaml.org,2002:int"
_BOOL_TAG = "tag:yaml.org,2002:bool"


def _document(text: str, label: str, schema: str) -> Obj:
    root = Obj(compose_yaml(text, label), label, "file")
    first = next(iter(root.keys), None)
    if first != "schema":
        raise root.error("the first key must be 'schema'")
    found = root.text("schema")
    if found != schema:
        raise root.error(f"schema is {found!r}, expected {schema!r}", root.value("schema"))
    return root


# ---------------------------------------------------------------------------
# Targets


@dataclass(frozen=True, slots=True)
class Target:
    name: str
    description: str
    triple: str
    clang_args: tuple[str, ...]
    stl: StlName
    label: str


def parse_target(text: str, label: str) -> Target:
    doc = _document(text, label, SCHEMA_TARGET)
    doc.check_keys(
        ("schema", "name", "description", "triple", "clang-args", "stl"), ("name", "triple", "stl")
    )
    name = doc.text("name")
    if not _NAME_RE.match(name):
        raise doc.error(f"target name {name!r} is not valid", doc.value("name"))
    triple = doc.text("triple")
    if not _TRIPLE_RE.match(triple):
        raise doc.error(f"triple {triple!r} is not valid", doc.value("triple"))
    clang_args = doc.text_list("clang-args")
    for arg in clang_args:
        if not _SAFE_CLANG_ARG_RE.match(arg) or _FORBIDDEN_CLANG_ARG_RE.match(arg):
            raise doc.error(
                f"clang argument {arg!r} is not allowed in a target file", doc.value("clang-args")
            )
    stl = doc.text("stl")
    if stl not in STL_NAMES:
        raise doc.error(f"stl {stl!r} is not one of {', '.join(STL_NAMES)}", doc.value("stl"))
    return Target(
        name=name,
        description=doc.opt_text("description", "") or "",
        triple=triple,
        clang_args=tuple(clang_args),
        stl=stl,
        label=label,
    )


def bundled_target_names() -> list[str]:
    folder = resources.files("ksygen") / "data" / "targets"
    names = [p.name[: -len(".yaml")] for p in folder.iterdir() if p.name.endswith(".yaml")]
    return sorted(names, key=_target_order)


_TARGET_ORDER = ("msvc-x64", "x64-sysv", "arm64-apple", "arm64-aapcs")


def _target_order(name: str) -> tuple[int, str]:
    return (_TARGET_ORDER.index(name) if name in _TARGET_ORDER else len(_TARGET_ORDER), name)


def looks_like_path(spec: str) -> bool:
    return "/" in spec or "\\" in spec or spec.endswith((".yaml", ".yml"))


def load_target(spec: str, limits: Limits = DEFAULT_LIMITS) -> Target:
    """A bundled target by name, or a ``ksygen-target/1`` file by path."""
    if not looks_like_path(spec):
        if spec not in bundled_target_names():
            names = ", ".join(bundled_target_names())
            raise fail(
                "data-file", f"unknown target {spec!r} (bundled: {names}; or give a file path)"
            )
        return parse_target(
            _bundled_text("targets", f"{spec}.yaml"), f"<ksygen>/targets/{spec}.yaml"
        )
    path = Path(spec)
    return parse_target(read_limited(path, limits.data_file_bytes, spec), spec)


# ---------------------------------------------------------------------------
# STL models


@dataclass(frozen=True, slots=True)
class StlModel:
    name: StlName
    pointer_bits: int
    types: dict[str, tuple[int, int]]


def parse_stl(text: str, label: str) -> StlModel:
    doc = _document(text, label, SCHEMA_STL)
    doc.check_keys(("schema", "name", "pointer-bits", "types"), ("name", "pointer-bits", "types"))
    name = doc.text("name")
    if name not in STL_NAMES:
        raise doc.error(
            f"STL name {name!r} is not one of {', '.join(STL_NAMES)}", doc.value("name")
        )
    pointer_bits = doc.integer("pointer-bits")
    if pointer_bits not in (32, 64):
        raise doc.error("pointer-bits is not 32 or 64", doc.value("pointer-bits"))
    types: dict[str, tuple[int, int]] = {}
    for key, key_node, value_node in doc.items("types", "types"):
        if not _STL_KEY_RE.match(key):
            raise doc.error(f"type name {key!r} is not a class template in std", key_node)
        entry = Obj(value_node, label, f"type {key}")
        entry.check_keys(("size", "align"), ("size", "align"))
        size = entry.integer("size", 0, 1 << 20)
        align = _align(entry)
        types[key] = (size, align)
    return StlModel(name=name, pointer_bits=pointer_bits, types=types)


def _align(entry: Obj, key: str = "align") -> int:
    align = entry.integer(key, 1, 4096)
    if align & (align - 1):
        raise entry.error(f"{entry.what}: {key!r} is not a power of two", entry.value(key))
    return align


def load_stl(name: StlName) -> StlModel:
    file_name = STL_FILES[name]
    return parse_stl(_bundled_text("stl", f"{file_name}.yaml"), f"<ksygen>/stl/{file_name}.yaml")


def bundled_stl_exists(name: StlName) -> bool:
    return (resources.files("ksygen") / "data" / "stl" / f"{STL_FILES[name]}.yaml").is_file()


# ---------------------------------------------------------------------------
# Type maps and presets

MapKind = Literal["ksy", "fields", "opaque", "array"]


@dataclass(frozen=True, slots=True)
class MapField:
    name: str
    ksy: str | None
    type: str | None


@dataclass(frozen=True, slots=True)
class MapEntry:
    key: str
    kind: MapKind
    ksy: str | None = None
    fields: tuple[MapField, ...] = ()
    size: int | None = None
    align: int | None = None
    todo: str | None = None
    element_param: int | None = None
    count_param: int | None = None
    declare: bool = True
    template_params: int | None = None
    key_candidate: bool = False
    warn: str | None = None
    label: str = ""
    line: int = 0


@dataclass(frozen=True, slots=True)
class TypeMap:
    name: str
    description: str
    macros: tuple[str, ...]
    macro_patterns: tuple[str, ...]
    stub_includes: tuple[str, ...]
    types: dict[str, MapEntry] = field(default_factory=dict)
    label: str = ""


_ENTRY_KEYS = (
    "ksy",
    "fields",
    "size",
    "align",
    "opaque",
    "todo",
    "array",
    "declare",
    "template-params",
    "key-candidate",
    "warn",
)


def parse_type_map(text: str, label: str) -> TypeMap:
    doc = _document(text, label, SCHEMA_TYPES)
    doc.check_keys(
        ("schema", "name", "description", "macros", "macro-patterns", "stub-includes", "types"),
        ("name",),
    )
    name = doc.text("name")
    if not _NAME_RE.match(name):
        raise doc.error(f"map name {name!r} is not valid", doc.value("name"))
    macros = doc.text_list("macros")
    for macro in macros:
        if not _MACRO_RE.match(macro):
            raise doc.error(f"macro {macro!r} is not valid", doc.value("macros"))
    patterns = doc.text_list("macro-patterns")
    for pattern in patterns:
        if not _MACRO_PATTERN_RE.match(pattern) or not _compiles(pattern):
            raise doc.error(
                f"macro pattern {pattern!r} is not allowed", doc.value("macro-patterns")
            )
    stubs = doc.text_list("stub-includes")
    for glob in stubs:
        if not _GLOB_RE.match(glob):
            raise doc.error(f"include pattern {glob!r} is not valid", doc.value("stub-includes"))
    types: dict[str, MapEntry] = {}
    if doc.has("types"):
        for key, key_node, value_node in doc.items("types", "types"):
            if not _QUALIFIED_RE.match(key):
                raise doc.error(f"type name {key!r} is not valid", key_node)
            if key.split("::")[0] == "std":
                raise doc.error(
                    f"type {key}: standard library classes come from the STL model (--stl), "
                    "not from a type map",
                    key_node,
                )
            types[key] = _parse_entry(key, Obj(value_node, label, f"type {key}"), line_of(key_node))
    return TypeMap(
        name=name,
        description=doc.opt_text("description", "") or "",
        macros=tuple(macros),
        macro_patterns=tuple(patterns),
        stub_includes=tuple(stubs),
        types=types,
        label=label,
    )


def _compiles(pattern: str) -> bool:
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def _parse_entry(key: str, entry: Obj, line: int) -> MapEntry:
    entry.check_keys(_ENTRY_KEYS)
    kinds = [k for k in ("ksy", "fields", "opaque", "array") if entry.has(k)]
    if len(kinds) != 1:
        raise entry.error(f"{entry.what}: give exactly one of ksy, fields, opaque, array")
    kind: MapKind = kinds[0]  # type: ignore[assignment]
    common = {
        "declare": entry.boolean("declare", True),
        "template_params": entry.integer("template-params", 1, 16)
        if entry.has("template-params")
        else None,
        "key_candidate": entry.boolean("key-candidate", False),
        "warn": entry.opt_text("warn"),
        "label": entry.label,
        "line": line,
    }
    if entry.has("todo") and kind != "opaque":
        raise entry.error(f"{entry.what}: 'todo' is only for opaque entries", entry.value("todo"))
    if kind != "fields":
        for extra in ("size", "align"):
            if entry.has(extra):
                raise entry.error(
                    f"{entry.what}: {extra!r} is only for entries with fields", entry.value(extra)
                )
    if kind == "ksy":
        ksy = entry.text("ksy")
        if ksy not in PRIMITIVES:
            raise entry.error(f"{entry.what}: {ksy!r} is not a primitive type", entry.value("ksy"))
        return MapEntry(key, "ksy", ksy=ksy, **common)  # type: ignore[arg-type]
    if kind == "fields":
        entry.check_keys(_ENTRY_KEYS, ("size", "align"))
        fields: list[MapField] = []
        for node in entry.node_list("fields"):
            item = Obj(node, entry.label, f"{entry.what}, field")
            item.check_keys(("name", "ksy", "type"), ("name",))
            field_name = item.text("name")
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", field_name):
                raise item.error(f"field name {field_name!r} is not valid", item.value("name"))
            if item.has("ksy") == item.has("type"):
                raise item.error(f"{item.what} {field_name}: give exactly one of ksy, type")
            ksy_value = item.opt_text("ksy")
            if ksy_value is not None and ksy_value not in PRIMITIVES:
                raise item.error(f"{ksy_value!r} is not a primitive type", item.value("ksy"))
            type_value = item.opt_text("type")
            if type_value is not None and not _QUALIFIED_RE.match(type_value):
                raise item.error(f"type {type_value!r} is not valid", item.value("type"))
            fields.append(MapField(field_name, ksy_value, type_value))
        if not fields:
            raise entry.error(f"{entry.what}: 'fields' is empty", entry.value("fields"))
        return MapEntry(
            key,
            "fields",
            fields=tuple(fields),
            size=entry.integer("size", 1, 1 << 24),
            align=_align(entry),
            **common,  # type: ignore[arg-type]
        )
    if kind == "opaque":
        opaque = entry.sub("opaque", f"{entry.what}, opaque")
        opaque.check_keys(("size", "align"), ("size", "align"))
        return MapEntry(
            key,
            "opaque",
            size=opaque.integer("size", 1, 1 << 24),
            align=_align(opaque),
            todo=entry.opt_text("todo"),
            **common,  # type: ignore[arg-type]
        )
    array = entry.sub("array", f"{entry.what}, array")
    array.check_keys(("element-param", "count-param"), ("element-param", "count-param"))
    params = common["template_params"]
    if params is None:
        raise entry.error(f"{entry.what}: an array entry needs 'template-params'")
    element_param = array.integer("element-param", 0, 15)
    count_param = array.integer("count-param", 0, 15)
    assert isinstance(params, int)
    if element_param == count_param or max(element_param, count_param) >= params:
        raise array.error(
            f"{array.what}: element-param and count-param must be two different parameters "
            f"below template-params ({params})"
        )
    return MapEntry(
        key,
        "array",
        element_param=element_param,
        count_param=count_param,
        **common,  # type: ignore[arg-type]
    )


def bundled_preset_names() -> list[str]:
    folder = resources.files("ksygen") / "data" / "presets"
    if not folder.is_dir():
        return []
    return sorted(p.name[: -len(".yaml")] for p in folder.iterdir() if p.name.endswith(".yaml"))


def load_preset(name: str) -> TypeMap:
    if name not in bundled_preset_names():
        known = ", ".join(bundled_preset_names()) or "none"
        raise fail("data-file", f"unknown preset {name!r} (bundled: {known})")
    return parse_type_map(_bundled_text("presets", f"{name}.yaml"), f"<ksygen>/presets/{name}.yaml")


def load_type_map(path: str, limits: Limits = DEFAULT_LIMITS, label: str | None = None) -> TypeMap:
    """A user map. ``label`` is the name written in output and diagnostics (default: path)."""
    shown = path if label is None else label
    return parse_type_map(read_limited(Path(path), limits.data_file_bytes, shown), shown)


def merge_type_maps(maps: Iterable[TypeMap]) -> dict[str, MapEntry]:
    """Later maps override earlier ones, entry by entry. A field's type must name an entry
    that is not a class template, and records with fields must not contain each other."""
    merged: dict[str, MapEntry] = {}
    for type_map in maps:
        merged.update(type_map.types)
    for entry in merged.values():
        for map_field in entry.fields:
            if map_field.type is None:
                continue
            target = merged.get(map_field.type)
            problem = None
            if target is None:
                problem = "is not in any map"
            elif target.template_params is not None or target.kind == "array":
                problem = "is a class template"
            if problem is not None:
                raise fail(
                    "data-file",
                    f"type {entry.key}, field {map_field.name}: {map_field.type!r} {problem}",
                    file=entry.label,
                    line=entry.line,
                )
    for entry in merged.values():
        _check_containment(entry, merged, [])
    return merged


def _check_containment(entry: MapEntry, merged: dict[str, MapEntry], path: list[str]) -> None:
    if entry.key in path:
        cycle = " -> ".join([*path[path.index(entry.key) :], entry.key])
        raise fail(
            "data-file",
            f"type {entry.key}: the records contain each other ({cycle})",
            file=entry.label,
            line=entry.line,
        )
    for map_field in entry.fields:
        if map_field.type is not None:
            _check_containment(merged[map_field.type], merged, [*path, entry.key])


@dataclass(frozen=True, slots=True)
class CombinedMaps:
    """The maps of one run, in order: presets first, then user maps (later entries win)."""

    names: tuple[str, ...] = ()
    types: dict[str, MapEntry] = field(default_factory=dict)
    macros: tuple[str, ...] = ()
    macro_patterns: tuple[str, ...] = ()
    stub_includes: tuple[str, ...] = ()

    def key_candidates(self) -> frozenset[str]:
        """The names of the entries marked ``key-candidate``."""
        return frozenset(name for name, entry in self.types.items() if entry.key_candidate)


def combine_type_maps(maps: Sequence[TypeMap]) -> CombinedMaps:
    """Merge the entries and collect the macros (a later definition of a name wins), patterns,
    and stubbed include names of every map."""
    macros: dict[str, str] = {}
    patterns: dict[str, None] = {}
    stubs: dict[str, None] = {}
    for type_map in maps:
        for macro in type_map.macros:
            macros[macro.split("(", 1)[0]] = macro
        patterns.update(dict.fromkeys(type_map.macro_patterns))
        stubs.update(dict.fromkeys(type_map.stub_includes))
    return CombinedMaps(
        names=tuple(m.name for m in maps),
        types=merge_type_maps(maps),
        macros=tuple(macros.values()),
        macro_patterns=tuple(patterns),
        stub_includes=tuple(stubs),
    )


# ---------------------------------------------------------------------------
# Comparison-draft name lists


@dataclass(frozen=True, slots=True)
class CompareNames:
    key_fields: tuple[str, ...]
    ignore_names: tuple[str, ...]
    time_names: tuple[str, ...]
    hex_names: tuple[str, ...]


def parse_compare_names(text: str, label: str) -> CompareNames:
    doc = _document(text, label, SCHEMA_COMPARE_DRAFT)
    keys = ("key-fields", "ignore-names", "time-names", "hex-names")
    doc.check_keys(("schema", *keys), keys)
    lists = {}
    for key in keys:
        values = doc.text_list(key)
        for value in values:
            if not re.match(r"^[a-z0-9_*?]+$", value):
                raise doc.error(f"name pattern {value!r} is not valid", doc.value(key))
        lists[key] = tuple(values)
    return CompareNames(
        key_fields=lists["key-fields"],
        ignore_names=lists["ignore-names"],
        time_names=lists["time-names"],
        hex_names=lists["hex-names"],
    )


def load_compare_names() -> CompareNames:
    return parse_compare_names(_bundled_text("compare-draft.yaml"), "<ksygen>/compare-draft.yaml")


# ---------------------------------------------------------------------------


def _bundled_text(*parts: str) -> str:
    node = resources.files("ksygen") / "data"
    for part in parts:
        node = node / part
    return node.read_text(encoding="utf-8")


def bundled_text(*parts: str) -> str:
    """The text of a bundled data file (``bundled_text("headers", "stdint.h")``)."""
    return _bundled_text(*parts)
