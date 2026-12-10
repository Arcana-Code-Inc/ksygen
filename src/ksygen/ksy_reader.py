"""Read any ``.ksy`` file safely into a tree of types, items, and enums with line numbers.

This is the input of the comparison-settings draft. It works on templates ksygen did not write:
only what the draft needs is read, and items it cannot follow (behind ``if``, ``switch-on``,
or a type with parameters) are skipped with a ``skipped`` note. Imports are never read. The
text is untrusted: its size and nesting are limited, and anchors and aliases are refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

from ksygen.datafiles import compose_yaml, line_of
from ksygen.diagnostics import Diagnostic, fail
from ksygen.limits import DEFAULT_LIMITS, Limits

_STR_TAG = "tag:yaml.org,2002:str"
_INT_TAG = "tag:yaml.org,2002:int"
# Identifiers as Kaitai Struct allows them; anything else cannot be written in a path.
_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(?:::[a-z][a-z0-9_]*)*$")
_INT_RE = re.compile(r"^[us][1248](?:le|be)?$")
_FLOAT_RE = re.compile(r"^f[48](?:le|be)?$")
_BITS_RE = re.compile(r"^b([0-9]+)(?:le|be)?$")


@dataclass(slots=True, eq=False)
class KsyEnum:
    name: str
    owner: KsyType
    values: tuple[int, ...]
    line: int

    @property
    def qualified(self) -> str:
        """The name as seen from the root type (``kind``, ``header::kind``)."""
        return "::".join((*self.owner.path, self.name))


@dataclass(slots=True, eq=False)
class KsyItem:
    id: str
    line: int
    type_name: str | None = None  # None for bytes (``size``, ``contents``)
    repeated: bool = False
    enum_name: str | None = None
    role: str | None = None  # ``-ksygen-role``
    user_type: KsyType | None = None  # resolved by ``read``

    @property
    def kind(self) -> str:
        """``int``, ``float``, ``bool`` (``b1``), ``str``, ``bytes``, or ``user``."""
        name = self.type_name
        if name is None:
            return "bytes"
        if _INT_RE.match(name):
            return "int"
        if _FLOAT_RE.match(name):
            return "float"
        bits = _BITS_RE.match(name)
        if bits:
            return "bool" if bits.group(1) == "1" else "int"
        if name in ("str", "strz"):
            return "str"
        return "user"

    @property
    def unsigned_4_or_8(self) -> bool:
        return (
            self.type_name is not None
            and re.match(r"^u[48](?:le|be)?$", self.type_name) is not None
        )


@dataclass(slots=True, eq=False)
class KsyType:
    name: str
    path: tuple[str, ...]  # the type names from the root (empty for the root)
    line: int
    parent: KsyType | None = None
    seq: list[KsyItem] = field(default_factory=list)
    types: dict[str, KsyType] = field(default_factory=dict)
    enums: dict[str, KsyEnum] = field(default_factory=dict)


@dataclass(slots=True)
class KsySpec:
    root: KsyType
    notes: list[Diagnostic] = field(default_factory=list)


def read(text: str, label: str, limits: Limits = DEFAULT_LIMITS) -> KsySpec:
    """Read a ``.ksy`` text. Raises ``KsygenError`` (exit 2) when it is not one."""
    if len(text.encode("utf-8")) > limits.ksy_bytes:
        raise fail("limit", f".ksy input is larger than {limits.ksy_bytes} bytes", file=label)
    node = compose_yaml(text, label, max_depth=limits.yaml_depth, code="parse")
    reader = _Reader(label)
    root = reader.type_def(node, "", (), None, top=True)
    reader.resolve(root)
    return KsySpec(root, reader.notes)


def find_type(at: KsyType, name: str) -> KsyType | None:
    """A type name (``item``, ``header::kind``) as Kaitai Struct resolves it from ``at``: the
    first part in ``at`` and then its enclosing types, the rest inside that type."""
    first, *rest = name.split("::")
    scope: KsyType | None = at
    found: KsyType | None = None
    while scope is not None and found is None:
        found = scope.types.get(first)
        scope = scope.parent
    for part in rest:
        if found is None:
            return None
        found = found.types.get(part)
    return found


def find_enum(at: KsyType, name: str) -> KsyEnum | None:
    *owner, last = name.split("::")
    if owner:
        holder = find_type(at, "::".join(owner))
        return None if holder is None else holder.enums.get(last)
    scope: KsyType | None = at
    while scope is not None:
        if last in scope.enums:
            return scope.enums[last]
        scope = scope.parent
    return None


class _Reader:
    def __init__(self, label: str) -> None:
        self.label = label
        self.notes: list[Diagnostic] = []

    def error(self, message: str, node: yaml.Node) -> Exception:
        return fail("parse", f"not a .ksy file: {message}", file=self.label, line=line_of(node))

    def skip(self, item_id: str, reason: str, node: yaml.Node) -> None:
        self.notes.append(
            Diagnostic.of(
                "skipped",
                f"{item_id} is not in the comparison draft: {reason}",
                file=self.label,
                line=line_of(node),
            )
        )

    def mapping(self, node: yaml.Node, what: str) -> dict[str, yaml.Node]:
        if not isinstance(node, yaml.MappingNode):
            raise self.error(f"{what} is not a mapping", node)
        result: dict[str, yaml.Node] = {}
        for key, value in node.value:
            if isinstance(key, yaml.ScalarNode) and key.tag == _STR_TAG:
                result.setdefault(key.value, value)
        return result

    def type_def(
        self,
        node: yaml.Node,
        name: str,
        path: tuple[str, ...],
        parent: KsyType | None,
        *,
        top: bool = False,
    ) -> KsyType:
        keys = self.mapping(node, "the document" if top else f"type {name}")
        ty = KsyType(name, path, line_of(node), parent)
        types = keys.get("types")
        if types is not None:
            for type_name, type_node in self.mapping(types, "types").items():
                if _ID_RE.match(type_name):
                    sub_path = (*path, type_name)
                    ty.types[type_name] = self.type_def(type_node, type_name, sub_path, ty)
        enums = keys.get("enums")
        if enums is not None:
            for enum_name, enum_node in self.mapping(enums, "enums").items():
                if _ID_RE.match(enum_name):
                    ty.enums[enum_name] = self.enum_def(enum_node, enum_name, ty)
        seq = keys.get("seq")
        if seq is not None:
            if not isinstance(seq, yaml.SequenceNode):
                raise self.error("seq is not a list", seq)
            for item_node in seq.value:
                item = self.item(item_node)
                if item is not None:
                    ty.seq.append(item)
        return ty

    def enum_def(self, node: yaml.Node, name: str, owner: KsyType) -> KsyEnum:
        values: list[int] = []
        if isinstance(node, yaml.MappingNode):
            for key, _ in node.value:
                if isinstance(key, yaml.ScalarNode) and key.tag == _INT_TAG:
                    try:
                        values.append(int(key.value.replace("_", ""), 0))
                    except ValueError:
                        continue
        return KsyEnum(name, owner, tuple(values), line_of(node))

    def item(self, node: yaml.Node) -> KsyItem | None:
        keys = self.mapping(node, "a seq item")
        id_node = keys.get("id")
        item_id = id_node.value if isinstance(id_node, yaml.ScalarNode) else None
        if not isinstance(item_id, str) or not _ID_RE.match(item_id):
            self.skip(repr(item_id) if item_id else "an item", "it has no usable id", node)
            return None
        if "if" in keys:
            self.skip(item_id, "it is read only under a condition (if)", node)
            return None
        item = KsyItem(item_id, line_of(node), repeated="repeat" in keys)
        type_node = keys.get("type")
        if type_node is not None:
            if isinstance(type_node, yaml.MappingNode):
                self.skip(item_id, "its type is chosen when it is read (switch-on)", node)
                return None
            text = type_node.value if isinstance(type_node, yaml.ScalarNode) else None
            if not isinstance(text, str) or not _NAME_RE.match(text):
                self.skip(item_id, "its type is computed or has parameters", node)
                return None
            item.type_name = text
        for key, attr in (("enum", "enum_name"), ("-ksygen-role", "role")):
            value = keys.get(key)
            if isinstance(value, yaml.ScalarNode) and value.tag == _STR_TAG:
                setattr(item, attr, value.value)
        return item

    def resolve(self, root: KsyType) -> None:
        """Resolve each item's user type; an item whose type is not in the file is kept as a
        value (imports are not read) with a note."""
        stack = [root]
        while stack:
            ty = stack.pop()
            stack.extend(reversed(ty.types.values()))
            for item in ty.seq:
                if item.kind != "user" or item.type_name is None:
                    continue
                item.user_type = find_type(ty, item.type_name)
                if item.user_type is None:
                    self.notes.append(
                        Diagnostic.of(
                            "skipped",
                            f"type {item.type_name} of {item.id} is not in this file "
                            "(imports are not read); only rules on its name apply",
                            file=self.label,
                            line=item.line,
                        )
                    )
