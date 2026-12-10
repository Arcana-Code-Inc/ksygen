"""Deterministic YAML emitter for the subset ksygen writes.

The output is built from a small tree (:class:`Mapping`, :class:`Sequence`, :class:`Flow`, and
scalars) and written with fixed rules, so the bytes never depend on a YAML library's version:
UTF-8, LF, 2-space indentation, sequences indented under their key, and a final newline.

A string is written plain only when it reads back as the same string under both YAML 1.1 and
YAML 1.2; otherwise it is single-quoted (double-quoted if it holds control characters).
:class:`Expr` strings (Kaitai Struct expressions) are always single-quoted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TypeAlias

import yaml
import yaml.nodes
import yaml.resolver


class Expr(str):
    """A Kaitai Struct expression. Always single-quoted."""

    __slots__ = ()


class Number(str):
    """A decimal number written plain (``0.001``). The caller checks its form."""

    __slots__ = ()


Scalar: TypeAlias = str | int | bool


@dataclass(slots=True)
class Flow:
    """A flow sequence of scalars: ``[a, b]``."""

    items: list[Scalar]


@dataclass(slots=True)
class Entry:
    key: Scalar
    value: Node
    comments: list[str] = field(default_factory=list)
    trailing: str | None = None


@dataclass(slots=True)
class Mapping:
    entries: list[Entry] = field(default_factory=list)

    def add(
        self,
        key: Scalar,
        value: Node,
        *,
        comments: list[str] | None = None,
        trailing: str | None = None,
    ) -> Mapping:
        self.entries.append(Entry(key, value, list(comments or []), trailing))
        return self


@dataclass(slots=True)
class Item:
    value: Node
    comments: list[str] = field(default_factory=list)
    trailing: str | None = None


@dataclass(slots=True)
class Sequence:
    items: list[Item] = field(default_factory=list)

    def add(
        self, value: Node, *, comments: list[str] | None = None, trailing: str | None = None
    ) -> Sequence:
        self.items.append(Item(value, list(comments or []), trailing))
        return self


Node: TypeAlias = Scalar | Flow | Mapping | Sequence

_INDENT = "  "
_STR_TAG = "tag:yaml.org,2002:str"
_RESOLVER = yaml.resolver.Resolver()

# Plain scalars that YAML 1.2 (core schema) resolves to something other than a string.
_YAML12_NON_STRING = re.compile(
    r"""^(?:
        null|Null|NULL|~
      | true|True|TRUE|false|False|FALSE
      | [-+]?[0-9]+
      | 0o[0-7]+
      | 0x[0-9a-fA-F]+
      | [-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?
      | [-+]?\.(?:inf|Inf|INF)
      | \.(?:nan|NaN|NAN)
    )$""",
    re.VERBOSE,
)
_PLAIN_CHARS = re.compile(r"^[\x21-\x7e ]+$")
_INDICATORS = set("-?:,[]{}#&*!|>'\"%@`")
_FLOW_SPECIAL = set(",[]{}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]")


def is_plain_safe(text: str, *, in_flow: bool = False) -> bool:
    """True when ``text`` can be written as a plain scalar and read back unchanged."""
    if not text or text != text.strip() or not _PLAIN_CHARS.match(text):
        return False
    first = text[0]
    # "-x", "?x", ":x" are plain when the indicator is followed by a non-space character.
    if first in _INDICATORS and (first not in "-?:" or len(text) == 1 or text[1] == " "):
        return False
    if ": " in text or " #" in text or text.endswith(":"):
        return False
    if in_flow and (any(c in _FLOW_SPECIAL for c in text) or ":" in text):
        return False
    if text.startswith(("---", "...")):
        return False
    if _YAML12_NON_STRING.match(text):
        return False
    tag = _RESOLVER.resolve(yaml.nodes.ScalarNode, text, (True, False))  # type: ignore[no-untyped-call]
    return bool(tag == _STR_TAG)


def quote(text: str) -> str:
    """Quote a string: single quotes, or double quotes when it holds control characters."""
    if _CONTROL.search(text):
        return _double_quote(text)
    return "'" + text.replace("'", "''") + "'"


def _double_quote(text: str) -> str:
    out = ['"']
    for ch in text:
        code = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif _CONTROL.match(ch):
            out.append(f"\\x{code:02x}" if code <= 0xFF else f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def scalar(value: Scalar, *, in_flow: bool = False) -> str:
    """The text of one scalar."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Expr):
        return quote(str(value))
    if isinstance(value, Number):
        return str(value)
    if is_plain_safe(value, in_flow=in_flow):
        return value
    return quote(value)


def comment(text: str) -> str:
    """A comment's text on one line."""
    return "# " + " ".join(_CONTROL.sub(" ", text).split())


def dump(document: Mapping, header: list[str] | None = None) -> str:
    """Write a document: header comment lines, then the top-level mapping."""
    lines = [comment(h) for h in header or []]
    _mapping(document, 0, lines)
    return "\n".join(lines) + "\n"


def _with_trailing(text: str, trailing: str | None) -> str:
    return text if trailing is None else f"{text}  {comment(trailing)}"


def _inline(value: Node) -> str | None:
    if isinstance(value, Flow):
        return "[" + ", ".join(scalar(v, in_flow=True) for v in value.items) + "]"
    if isinstance(value, Mapping):
        return "{}" if not value.entries else None
    if isinstance(value, Sequence):
        return "[]" if not value.items else None
    return scalar(value)


def _mapping(mapping: Mapping, depth: int, lines: list[str]) -> None:
    pad = _INDENT * depth
    for entry in mapping.entries:
        lines.extend(pad + comment(c) for c in entry.comments)
        key = scalar(entry.key)
        inline = _inline(entry.value)
        if inline is not None:
            lines.append(_with_trailing(f"{pad}{key}: {inline}", entry.trailing))
        else:
            lines.append(_with_trailing(f"{pad}{key}:", entry.trailing))
            _block(entry.value, depth + 1, lines)


def _block(value: Node, depth: int, lines: list[str]) -> None:
    if isinstance(value, Mapping):
        _mapping(value, depth, lines)
    elif isinstance(value, Sequence):
        _sequence(value, depth, lines)
    else:  # pragma: no cover - scalars are always inline
        raise TypeError("not a block node")


def _sequence(sequence: Sequence, depth: int, lines: list[str]) -> None:
    pad = _INDENT * depth
    for item in sequence.items:
        lines.extend(pad + comment(c) for c in item.comments)
        value = item.value
        if isinstance(value, Mapping) and value.entries:
            first, rest = value.entries[0], value.entries[1:]
            lines.extend(pad + comment(c) for c in first.comments)
            key = scalar(first.key)
            inline = _inline(first.value)
            if inline is not None:
                trailing = first.trailing if first.trailing is not None else item.trailing
                lines.append(_with_trailing(f"{pad}- {key}: {inline}", trailing))
            else:
                lines.append(_with_trailing(f"{pad}- {key}:", first.trailing))
                _block(first.value, depth + 2, lines)
            _mapping(Mapping(rest), depth + 1, lines)
            continue
        inline = _inline(value)
        if inline is not None:
            lines.append(_with_trailing(f"{pad}- {inline}", item.trailing))
        else:
            lines.append(f"{pad}-")
            _block(value, depth + 1, lines)
