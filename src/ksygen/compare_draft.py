"""Draft comparison settings (``arcanadiff-template-compare/1``) from any ``.ksy``.

The draft is made from the template's text alone (through ``ksy_reader``), so it works on
templates ksygen did not write. Every guess ends with a ``# guessed: <reason>`` comment; the
user reviews the draft before using it. Only the keys the format defines are written.

Paths are concrete (``$.slots[*].items[*]``) when the type graph is acyclic and one rule
matches at most 16 items with the same id, at most 64 levels deep; otherwise the rule is
written once as ``**.<id>``. Padding is always the single pattern ``**.pad_*``. Entries are
ordered by their first path in depth-first item order.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from ksygen import __version__, yamlout
from ksygen.datafiles import CompareNames
from ksygen.ksy_reader import KsyItem, KsySpec, KsyType, find_enum

SCHEMA = "arcanadiff-template-compare/1"
MAX_CONCRETE = 16
MAX_DEPTH = 64
MAX_KEY_FIELDS = 16
_PADDING = "pad_*"
_SORT_DEPTH = MAX_DEPTH + 2

Step = tuple[KsyType, int]  # a seq item: its type and index
Body = tuple[tuple[str, yamlout.Node], ...]


@dataclass(slots=True)
class _Group:
    """The items one rule matched that share an id, with what their entries hold."""

    section: str
    id: str
    reason: str | None
    suffix: str  # "[*]" to name the elements of an array
    body: Body = ()
    pattern_only: str | None = None  # the one path written, whatever the items
    members: list[Step] = field(default_factory=list)


@dataclass(slots=True)
class _Entry:
    path: str
    sort: tuple[tuple[int, ...], int]
    group: _Group


def is_flags(values: Iterable[int]) -> bool:
    """A flag enum: every nonzero value a power of two, at least three of them."""
    nonzero = {v for v in values if v != 0}
    return len(nonzero) >= 3 and all(v > 0 and v & (v - 1) == 0 for v in nonzero)


def draft(
    spec: KsySpec,
    label: str,
    names: CompareNames,
    *,
    tolerance: str | None = None,
    key_types: frozenset[str] = frozenset(),
) -> str:
    """The draft for a template read by ``ksy_reader``. ``label`` is the template's file name.
    ``key_types`` are top-level type names a type map marks as key candidates."""
    graph = _Graph(spec.root)
    groups: dict[tuple[str, ...], _Group] = {}

    def add(key: tuple[str, ...], group: _Group, step: Step) -> None:
        groups.setdefault(key, group).members.append(step)

    for ty in graph.types:
        for index, item in enumerate(ty.seq):
            step = (ty, index)
            ignore = _ignore(item, names)
            if ignore is not None:
                add(("ignore", *ignore[:2]), _ignore_group(item, *ignore), step)
            if tolerance is not None and item.kind == "float":
                body: Body = (("absolute", yamlout.Number(tolerance)),)
                group = _Group("tolerance", item.id, None, _elements(item), body)
                add(("tolerance", item.id), group, step)
            display = _display(ty, item, names)
            if display is not None:
                add(("display", item.id, *display[:2]), display[2], step)
            if item.repeated and item.user_type is not None:
                key = _key_fields(item.user_type, names, key_types)
                if key is not None:
                    fields, reason = key
                    values: list[yamlout.Scalar] = list(fields)
                    body = (("fields", yamlout.Flow(values)),)
                    group = _Group("keys", item.id, reason, "[*]", body)
                    add(("keys", item.id, *fields), group, step)

    sections: dict[str, list[_Entry]] = {"keys": [], "ignore": [], "tolerance": [], "display": []}
    for group in groups.values():
        sections[group.section].extend(graph.entries(group))

    document = yamlout.Mapping().add("schema", SCHEMA)
    for section, entries in sections.items():
        if entries:
            document.add(section, _section(section, entries))
    header = [
        f"Draft comparison settings by ksygen {__version__} for {label}."
        ' Review every "guessed" line.'
    ]
    return yamlout.dump(document, header)


def _elements(item: KsyItem) -> str:
    return "[*]" if item.repeated else ""


def _ignore(item: KsyItem, names: CompareNames) -> tuple[str, str, str | None] | None:
    """(rule, id, reason) for an ignored item."""
    if fnmatchcase(item.id, _PADDING):
        return ("padding", "", "padding")
    if item.role == "pointer":
        return ("pointer", item.id, "a pointer")
    if item.role == "vptr":
        return ("vptr", item.id, "the virtual-table pointer")
    matched = _first(item.id, names.ignore_names)
    if matched is None:
        return None
    if _first(item.id, names.time_names) is not None:
        return ("name", item.id, "guessed: a time stamp")
    return ("name", item.id, f'guessed: the name matches "{matched}"')


def _ignore_group(item: KsyItem, rule: str, _id: str, reason: str | None) -> _Group:
    if rule == "padding":
        return _Group("ignore", item.id, reason, "", pattern_only=f"**.{_PADDING}")
    return _Group("ignore", item.id, reason, "")


def _display(ty: KsyType, item: KsyItem, names: CompareNames) -> tuple[str, str, _Group] | None:
    """(format, enum, group) for an item shown in another format; one format per item."""
    suffix = _elements(item)
    if item.enum_name is not None:
        enum = find_enum(ty, item.enum_name)
        if enum is not None and is_flags(enum.values):
            body: tuple[tuple[str, yamlout.Node], ...] = (
                ("format", "flags"),
                ("enum", enum.qualified),
            )
            reason = f"guessed: {enum.name} has only bit values"
            return ("flags", enum.qualified, _Group("display", item.id, reason, suffix, body))
    if item.unsigned_4_or_8 and _first(item.id, names.time_names) is not None:
        group = _Group(
            "display", item.id, "guessed: a time stamp", suffix, (("format", "unixTime"),)
        )
        return ("unixTime", "", group)
    matched = _first(item.id, names.hex_names)
    if item.kind == "int" and matched is not None:
        reason = f'guessed: the name matches "{matched}"'
        return ("hex", "", _Group("display", item.id, reason, suffix, (("format", "hex"),)))
    return None


def _key_fields(
    element: KsyType, names: CompareNames, key_types: frozenset[str]
) -> tuple[tuple[str, ...], str] | None:
    """The key of an array whose elements are ``element``, and why."""
    for pattern in names.key_fields:
        for item in element.seq:
            if item.repeated or fnmatchcase(item.id, _PADDING) or not fnmatchcase(item.id, pattern):
                continue
            if item.user_type is not None:
                leaves = _leaves(item.user_type, item.id + ".")
                if leaves:
                    return leaves, f'guessed: the items have "{item.id}"'
            elif item.kind != "user":
                return (item.id,), f'guessed: the items have "{item.id}"'
    if len(element.path) == 1 and element.name in key_types:
        leaves = _leaves(element, "")
        if leaves:
            return leaves, f"guessed: {element.name} is a key type"
    return None


def _leaves(ty: KsyType, prefix: str) -> tuple[str, ...] | None:
    """The values of a key that is a user type, as dotted paths; None past 16 or none."""
    found: list[str] = []
    stack: list[tuple[KsyType, str, tuple[KsyType, ...]]] = [(ty, prefix, (ty,))]
    while stack:
        at, here, seen = stack.pop()
        nested: list[tuple[KsyType, str, tuple[KsyType, ...]]] = []
        for item in at.seq:
            if item.repeated or fnmatchcase(item.id, _PADDING):
                continue
            if item.user_type is not None:
                if item.user_type in seen or len(seen) >= MAX_DEPTH:
                    return None
                nested.append((item.user_type, f"{here}{item.id}.", (*seen, item.user_type)))
            elif item.kind != "user":
                found.append(here + item.id)
        stack.extend(reversed(nested))
        if len(found) > MAX_KEY_FIELDS:
            return None
    return tuple(found) or None


def _first(name: str, patterns: Sequence[str]) -> str | None:
    return next((p for p in patterns if fnmatchcase(name, p)), None)


def _section(section: str, entries: list[_Entry]) -> yamlout.Sequence:
    entries.sort(key=lambda e: e.sort)
    result = yamlout.Sequence()
    seen: set[str] = set()
    for entry in entries:
        if entry.path in seen:
            continue
        seen.add(entry.path)
        group = entry.group
        if section == "ignore":
            result.add(entry.path, trailing=group.reason)
            continue
        body = yamlout.Mapping().add("path", entry.path)
        for index, (key, value) in enumerate(group.body):
            body.add(key, value, trailing=group.reason if index == 0 else None)
        result.add(body)
    return result


class _Graph:
    """The types reached from the root through seq items, in depth-first order."""

    def __init__(self, root: KsyType) -> None:
        self.root = root
        self.types: list[KsyType] = []
        self.rank: dict[tuple[int, int], int] = {}
        self.first_path: dict[int, tuple[int, ...]] = {}
        self.parents: dict[int, list[Step]] = {}
        self.cyclic = False
        self._walk()
        self.occurrences: dict[int, int] = {}
        self.depth: dict[int, int] = {}
        if not self.cyclic:
            self._count()
        self._paths: dict[int, list[tuple[Step, ...]]] = {}

    def _walk(self) -> None:
        """Pre-order over the items; each type is entered at its first use."""
        root = self.root
        self.types.append(root)
        self.first_path[id(root)] = ()
        self._post: list[KsyType] = []
        stack: list[list[object]] = [[root, 0]]
        on_stack = {id(root)}
        while stack:
            frame = stack[-1]
            ty, index = frame[0], frame[1]
            assert isinstance(ty, KsyType) and isinstance(index, int)
            if index == len(ty.seq):
                stack.pop()
                on_stack.discard(id(ty))
                self._post.append(ty)
                continue
            frame[1] = index + 1
            self.rank[(id(ty), index)] = len(self.rank)
            target = ty.seq[index].user_type
            if target is None:
                continue
            self.parents.setdefault(id(target), []).append((ty, index))
            if id(target) in on_stack:
                self.cyclic = True
            if id(target) in self.first_path:
                continue
            path = self.first_path[id(ty)]
            self.first_path[id(target)] = (*path, index) if len(path) < _SORT_DEPTH else path
            self.types.append(target)
            stack.append([target, 0])
            on_stack.add(id(target))

    def _count(self) -> None:
        """Paths from the root to each type (16 or more counts as 17) and their longest length."""
        self.occurrences[id(self.root)] = 1
        self.depth[id(self.root)] = 0
        for ty in reversed(self._post):
            count = self.occurrences.get(id(ty), 0)
            depth = self.depth.get(id(ty), 0)
            for item in ty.seq:
                target = item.user_type
                if target is None:
                    continue
                key = id(target)
                self.occurrences[key] = min(MAX_CONCRETE + 1, self.occurrences.get(key, 0) + count)
                self.depth[key] = min(MAX_DEPTH + 1, max(self.depth.get(key, 0), depth + 1))

    def concrete(self, members: list[Step]) -> bool:
        if self.cyclic:
            return False
        total = sum(self.occurrences[id(ty)] for ty, _ in members)
        deepest = max(self.depth[id(ty)] for ty, _ in members)
        return total <= MAX_CONCRETE and deepest + 1 <= MAX_DEPTH

    def paths_to(self, ty: KsyType) -> list[tuple[Step, ...]]:
        if ty is self.root:
            return [()]
        cached = self._paths.get(id(ty))
        if cached is None:
            cached = [
                (*path, (parent, index))
                for parent, index in self.parents[id(ty)]
                for path in self.paths_to(parent)
            ]
            self._paths[id(ty)] = cached
        return cached

    def entries(self, group: _Group) -> list[_Entry]:
        firsts = [self._first_sort(ty, index) for ty, index in group.members]
        if group.pattern_only is not None or not self.concrete(group.members):
            path = group.pattern_only or f"**.{group.id}{group.suffix}"
            return [_Entry(path, min(firsts), group)]
        result = []
        for (ty, index), first in zip(group.members, firsts, strict=True):
            for steps in self.paths_to(ty):
                text = (
                    "$"
                    + "".join(f".{t.seq[i].id}{_elements(t.seq[i])}" for t, i in steps)
                    + f".{ty.seq[index].id}{group.suffix}"
                )
                sort = (*(i for _, i in steps), index)
                result.append(_Entry(text, (sort, first[1]), group))
        return result

    def _first_sort(self, ty: KsyType, index: int) -> tuple[tuple[int, ...], int]:
        path = self.first_path[id(ty)]
        if len(path) < _SORT_DEPTH:
            path = (*path, index)
        return path, self.rank[(id(ty), index)]
