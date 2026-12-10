"""Output names: snake_case, prefix stripping, enumerator prefixes, and collisions.

Identifiers follow Kaitai Struct's rule ``^[a-z][a-z0-9_]*$``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Sequence

ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")

_BOUNDARY_LOWER_UPPER = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_BOUNDARY_ACRONYM = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_NON_WORD = re.compile(r"[^a-z0-9]+")
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+")


def is_valid_id(text: str) -> bool:
    return bool(ID_RE.match(text))


def snake_case(name: str) -> str:
    """``HTTPServer`` -> ``http_server``, ``savedAt`` -> ``saved_at``, ``m_Pos2D`` -> ``m_pos2_d``.

    Split before an upper-case letter that follows a lower-case letter or digit, and before the
    last capital of an acronym followed by a lower-case letter; lower-case; replace other
    characters with ``_``; collapse repeated ``_``; trim ``_``.
    """
    text = _BOUNDARY_LOWER_UPPER.sub("_", name)
    text = _BOUNDARY_ACRONYM.sub("_", text)
    text = text.lower()
    text = _NON_WORD.sub("_", text)
    return text.strip("_")


def strip_prefix(name: str, prefixes: Sequence[str]) -> str:
    """Remove the first prefix in ``prefixes`` that ``name`` starts with (and is longer than)."""
    for prefix in prefixes:
        if prefix and name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix) :]
    return name


def field_id(name: str, prefixes: Sequence[str]) -> str:
    """The item id for a field. An empty or digit-led result gets ``f_``."""
    text = snake_case(strip_prefix(name, prefixes))
    if not text or not text[0].isalpha():
        text = "f_" + text
    return text


def unqualified(spelling: str) -> str:
    """Drop the namespace of the outer name: ``game::TVec<int, 3>`` -> ``TVec<int, 3>``."""
    head, sep, tail = spelling.partition("<")
    return head.rsplit("::", 1)[-1] + sep + tail


def type_id(base_name: str) -> str:
    """The type id for a record or enum name. Template arguments become tokens.

    ``TVec<double, 3>`` -> ``t_vec_double_3``. A result that does not start with a letter gets
    ``t_``.
    """
    name = unqualified(base_name)
    if "<" in name:
        tokens = [snake_case(t) for t in _TOKEN.findall(name)]
        text = "_".join(t for t in tokens if t)
    else:
        text = snake_case(name)
    text = re.sub(r"_+", "_", text).strip("_")
    if not text or not text[0].isalpha():
        text = "t_" + text
    return text


def enumerator_ids(enum_name: str, names: Sequence[str]) -> list[str]:
    """Ids for enumerators, with the enum's name or a common ``X_`` prefix removed.

    The enum's name is removed when every enumerator starts with it (``EItemType_Weapon`` ->
    ``weapon``); otherwise a prefix common to all enumerators that ends in ``_`` (``ITEM_``).
    A prefix is removed only when every enumerator keeps a valid non-empty name.
    """
    base = unqualified(enum_name)
    stripped = _strip_all(names, base, allow_bare=True)
    if stripped is None and len(names) >= 2:
        common = os.path.commonprefix(list(names))
        cut = common.rfind("_")
        if cut > 0:
            stripped = _strip_all(names, common[: cut + 1], allow_bare=False)
    chosen = stripped if stripped is not None else list(names)
    result = []
    for text in chosen:
        value = snake_case(text)
        if not value or not value[0].isalpha():
            value = "v_" + value
        result.append(value)
    return result


def _strip_all(names: Sequence[str], prefix: str, *, allow_bare: bool) -> list[str] | None:
    if not prefix:
        return None
    result = []
    for name in names:
        if not name.startswith(prefix):
            return None
        rest = name[len(prefix) :]
        if allow_bare:
            rest = rest.lstrip("_")
        snake = snake_case(rest)
        if not snake or not snake[0].isalpha():
            return None
        result.append(rest)
    return result


class Scope:
    """Unique ids in one scope: a repeat gets ``_2``, ``_3``, ... in order of appearance."""

    def __init__(self, reserved: Iterable[str] = ()) -> None:
        self._used: set[str] = set(reserved)

    def take(self, wanted: str) -> str:
        if wanted not in self._used:
            self._used.add(wanted)
            return wanted
        n = 2
        while f"{wanted}_{n}" in self._used:
            n += 1
        name = f"{wanted}_{n}"
        self._used.add(name)
        return name

    def __contains__(self, name: str) -> bool:
        return name in self._used
