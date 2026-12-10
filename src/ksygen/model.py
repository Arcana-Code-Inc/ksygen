"""The internal layout model.

A front end turns source into a :class:`Module`; every writer reads only the Module. The model
is internal: it has no schema version and may change in any release. The worker sends it to the
parent process as JSON (:func:`module_to_json` / :func:`module_from_json`); that JSON is internal
too.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal, TypeAlias

from ksygen.diagnostics import Diagnostic
from ksygen.limits import DEFAULT_LIMITS, Limits

RecordKind = Literal["struct", "union", "opaque"]
Role = Literal["pointer", "vptr", "opaque", "union"]

_ROLES: tuple[Role, ...] = ("pointer", "vptr", "opaque", "union")
_RECORD_KINDS: tuple[RecordKind, ...] = ("struct", "union", "opaque")


@dataclass(frozen=True, slots=True)
class SourceLoc:
    """A declaration's place. ``file`` is relative to the source root, with ``/`` separators."""

    file: str
    line: int
    column: int


@dataclass(frozen=True, slots=True)
class Todo:
    """A ``TODO`` for an item: its diagnostic code and message."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class IntTy:
    bytes: int
    signed: bool


@dataclass(frozen=True, slots=True)
class FloatTy:
    bytes: int


@dataclass(frozen=True, slots=True)
class BoolTy:
    bytes: int


@dataclass(frozen=True, slots=True)
class CharTy:
    """A character type (``char``, ``wchar_t``, ``char8_t``, ``char16_t``, ``char32_t``)."""

    bytes: int
    signed: bool


@dataclass(frozen=True, slots=True)
class RecordRef:
    id: str


@dataclass(frozen=True, slots=True)
class EnumRef:
    id: str


@dataclass(frozen=True, slots=True)
class PointerTy:
    bytes: int


@dataclass(frozen=True, slots=True)
class BytesTy:
    """Bytes of an element that cannot be read exactly. ``code`` names the reason."""

    size: int
    code: str


Ty: TypeAlias = IntTy | FloatTy | BoolTy | CharTy | RecordRef | EnumRef | PointerTy | BytesTy


@dataclass(slots=True)
class Field:
    """A member of a record, at a bit offset from the start of the record.

    ``member`` is the name that designates the member from outside the record (for
    ``offsetof`` and initializers), or None when it cannot be named there: a private or
    protected member, a hidden base member, a reference, an unnamed member, or the vptr.
    """

    name: str
    offset_bits: int
    size_bits: int
    ty: Ty
    dims: tuple[int, ...] = ()
    bitfield: bool = False
    flexible: bool = False
    source: SourceLoc | None = None
    notes: tuple[str, ...] = ()
    role: Role | None = None
    todos: tuple[Todo, ...] = ()
    member: str | None = None

    @property
    def count(self) -> int:
        """The number of elements (the product of ``dims``; 1 for a scalar)."""
        return math.prod(self.dims) if self.dims else 1


@dataclass(slots=True)
class Record:
    """A struct, union, or opaque record.

    ``name`` is the qualified spelling shown in docs (``game::SaveData``). ``base_name`` is the
    spelling output names are made from (``SaveData``, ``TVec<double, 3>``); it is None for an
    anonymous record, which is named after ``anon_parent`` and ``anon_member`` instead.
    """

    id: str
    name: str
    kind: RecordKind
    size: int
    align: int
    fields: list[Field] = field(default_factory=list)
    bases: tuple[str, ...] = ()
    source: SourceLoc | None = None
    opaque_reason: Todo | None = None
    base_name: str | None = None
    anon_parent: str | None = None
    anon_member: str | None = None


@dataclass(slots=True)
class EnumDef:
    id: str
    name: str
    base_name: str
    underlying: IntTy
    values: list[tuple[str, int]] = field(default_factory=list)
    flags: bool = False
    source: SourceLoc | None = None

    @property
    def aliases(self) -> dict[int, list[str]]:
        """Values that more than one enumerator has: value -> the later names."""
        first: dict[int, str] = {}
        result: dict[int, list[str]] = {}
        for name, value in self.values:
            if value in first:
                result.setdefault(value, []).append(name)
            else:
                first[value] = name
        return result


@dataclass(slots=True)
class Module:
    target: str
    triple: str
    root: str
    records: dict[str, Record] = field(default_factory=dict)
    enums: dict[str, EnumDef] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    extra_roots: list[str] = field(default_factory=list)
    # Identifiers a type map's macro patterns defined as empty (the harness defines them too).
    blanked_macros: list[str] = field(default_factory=list)


def is_flag_values(values: list[tuple[str, int]]) -> bool:
    """True when every nonzero value is a power of two and there are at least three of them
    (so that ``None, A, B`` with 0, 1, 2 is not taken for flags)."""
    nonzero = {v for _, v in values if v != 0}
    return len(nonzero) >= 3 and all(v > 0 and v & (v - 1) == 0 for v in nonzero)


# ---------------------------------------------------------------------------
# Invariants


def check_invariants(module: Module, limits: Limits = DEFAULT_LIMITS) -> list[str]:
    """Return the broken invariants (empty when the Module is sound)."""
    problems: list[str] = []
    if module.root not in module.records:
        problems.append(f"root {module.root!r} is not a record")
    for extra in module.extra_roots:
        if extra not in module.records:
            problems.append(f"extra type {extra!r} is not a record")
    for record_id, record in module.records.items():
        if record_id != record.id:
            problems.append(f"record key {record_id!r} differs from its id {record.id!r}")
        problems.extend(_check_record(module, record, limits))
    for enum_id, enum in module.enums.items():
        if enum_id != enum.id:
            problems.append(f"enum key {enum_id!r} differs from its id {enum.id!r}")
        if len(enum.values) > limits.enumerators:
            problems.append(f"enum {enum.name}: too many enumerators")
    return problems


def _check_record(module: Module, record: Record, limits: Limits) -> list[str]:
    where = f"record {record.name}"
    problems: list[str] = []
    if record.size < 0 or record.align < 1:
        problems.append(f"{where}: bad size or alignment ({record.size}, {record.align})")
    if record.kind == "opaque":
        if record.fields:
            problems.append(f"{where}: an opaque record has fields")
        return problems
    end_bits = record.size * 8
    previous_end = 0
    previous_offset = -1
    for index, fld in enumerate(record.fields):
        name = f"{where}, field {fld.name or '#' + str(index)}"
        if fld.offset_bits < previous_offset:
            problems.append(f"{name}: fields are not sorted by offset")
        previous_offset = fld.offset_bits
        if record.kind == "union" and fld.offset_bits != 0:
            problems.append(f"{name}: a union member is not at offset 0")
        if record.kind == "struct" and fld.offset_bits < previous_end:
            problems.append(f"{name}: overlaps the field before it")
        if fld.offset_bits + fld.size_bits > end_bits:
            problems.append(f"{name}: ends past the end of the record")
        if fld.flexible and index != len(record.fields) - 1:
            problems.append(f"{name}: a flexible array is not the last field")
        if fld.bitfield:
            if not isinstance(fld.ty, IntTy | BoolTy | EnumRef):
                problems.append(f"{name}: a bit-field is not an integer, bool, or enum")
            if not 1 <= fld.size_bits <= 64:
                problems.append(f"{name}: bit-field width {fld.size_bits} is not in 1..64")
            if fld.dims:
                problems.append(f"{name}: a bit-field has array dimensions")
        else:
            if fld.offset_bits % 8 != 0:
                problems.append(f"{name}: starts inside a byte")
            if fld.size_bits % 8 != 0:
                problems.append(f"{name}: size is not whole bytes")
        if any(d < 1 for d in fld.dims):
            problems.append(f"{name}: an array dimension is not positive")
        elif fld.count > limits.array_elements:
            problems.append(f"{name}: too many array elements")
        if isinstance(fld.ty, RecordRef) and fld.ty.id not in module.records:
            problems.append(f"{name}: unknown record {fld.ty.id!r}")
        if isinstance(fld.ty, EnumRef) and fld.ty.id not in module.enums:
            problems.append(f"{name}: unknown enum {fld.ty.id!r}")
        previous_end = max(previous_end, fld.offset_bits + fld.size_bits)
    if len(record.fields) > limits.fields_per_record:
        problems.append(f"{where}: too many fields")
    return problems


# ---------------------------------------------------------------------------
# JSON (internal, between the worker and the parent)

JsonObj: TypeAlias = dict[str, object]


def module_to_json(module: Module) -> JsonObj:
    return {
        "target": module.target,
        "triple": module.triple,
        "root": module.root,
        "extra_roots": list(module.extra_roots),
        "blanked_macros": list(module.blanked_macros),
        "records": [_record_to_json(r) for r in module.records.values()],
        "enums": [_enum_to_json(e) for e in module.enums.values()],
        "diagnostics": [d.to_json_obj() for d in module.diagnostics],
    }


def module_from_json(obj: object) -> Module:
    """Read a Module written by :func:`module_to_json`. Raises ValueError when malformed."""
    o = _obj(obj, "module")
    module = Module(
        target=_str(o, "target"),
        triple=_str(o, "triple"),
        root=_str(o, "root"),
        extra_roots=[_as_str(x, "extra root") for x in _list(o, "extra_roots")],
        blanked_macros=[_as_str(x, "macro") for x in _list(o, "blanked_macros")],
    )
    for item in _list(o, "records"):
        record = _record_from_json(item)
        module.records[record.id] = record
    for item in _list(o, "enums"):
        enum = _enum_from_json(item)
        module.enums[enum.id] = enum
    module.diagnostics = [
        Diagnostic.from_json_obj(_obj(d, "diagnostic")) for d in _list(o, "diagnostics")
    ]
    return module


def ty_to_json(ty: Ty) -> JsonObj:
    match ty:
        case IntTy(bytes=n, signed=s):
            return {"kind": "int", "bytes": n, "signed": s}
        case FloatTy(bytes=n):
            return {"kind": "float", "bytes": n}
        case BoolTy(bytes=n):
            return {"kind": "bool", "bytes": n}
        case CharTy(bytes=n, signed=s):
            return {"kind": "char", "bytes": n, "signed": s}
        case RecordRef(id=i):
            return {"kind": "record", "id": i}
        case EnumRef(id=i):
            return {"kind": "enum", "id": i}
        case PointerTy(bytes=n):
            return {"kind": "pointer", "bytes": n}
        case BytesTy(size=n, code=c):
            return {"kind": "bytes", "size": n, "code": c}


def ty_from_json(obj: object) -> Ty:
    o = _obj(obj, "type")
    kind = _str(o, "kind")
    if kind == "int":
        return IntTy(_int(o, "bytes"), _bool(o, "signed"))
    if kind == "float":
        return FloatTy(_int(o, "bytes"))
    if kind == "bool":
        return BoolTy(_int(o, "bytes"))
    if kind == "char":
        return CharTy(_int(o, "bytes"), _bool(o, "signed"))
    if kind == "record":
        return RecordRef(_str(o, "id"))
    if kind == "enum":
        return EnumRef(_str(o, "id"))
    if kind == "pointer":
        return PointerTy(_int(o, "bytes"))
    if kind == "bytes":
        return BytesTy(_int(o, "size"), _str(o, "code"))
    raise ValueError(f"unknown type kind {kind!r}")


def _source_to_json(src: SourceLoc | None) -> JsonObj | None:
    if src is None:
        return None
    return {"file": src.file, "line": src.line, "column": src.column}


def _source_from_json(obj: object) -> SourceLoc | None:
    if obj is None:
        return None
    o = _obj(obj, "source")
    return SourceLoc(_str(o, "file"), _int(o, "line"), _int(o, "column"))


def _todo_to_json(todo: Todo) -> JsonObj:
    return {"code": todo.code, "message": todo.message}


def _todo_from_json(obj: object) -> Todo:
    o = _obj(obj, "todo")
    return Todo(_str(o, "code"), _str(o, "message"))


def _field_to_json(fld: Field) -> JsonObj:
    return {
        "name": fld.name,
        "offset_bits": fld.offset_bits,
        "size_bits": fld.size_bits,
        "ty": ty_to_json(fld.ty),
        "dims": list(fld.dims),
        "bitfield": fld.bitfield,
        "flexible": fld.flexible,
        "source": _source_to_json(fld.source),
        "notes": list(fld.notes),
        "role": fld.role,
        "todos": [_todo_to_json(t) for t in fld.todos],
        "member": fld.member,
    }


def _field_from_json(obj: object) -> Field:
    o = _obj(obj, "field")
    role = o.get("role")
    if role is not None and role not in _ROLES:
        raise ValueError(f"unknown role {role!r}")
    return Field(
        name=_str(o, "name"),
        offset_bits=_int(o, "offset_bits"),
        size_bits=_int(o, "size_bits"),
        ty=ty_from_json(o.get("ty")),
        dims=tuple(_as_int(x, "dimension") for x in _list(o, "dims")),
        bitfield=_bool(o, "bitfield"),
        flexible=_bool(o, "flexible"),
        source=_source_from_json(o.get("source")),
        notes=tuple(_as_str(x, "note") for x in _list(o, "notes")),
        role=role,
        todos=tuple(_todo_from_json(t) for t in _list(o, "todos")),
        member=_opt_str(o, "member"),
    )


def _record_to_json(record: Record) -> JsonObj:
    return {
        "id": record.id,
        "name": record.name,
        "kind": record.kind,
        "size": record.size,
        "align": record.align,
        "fields": [_field_to_json(f) for f in record.fields],
        "bases": list(record.bases),
        "source": _source_to_json(record.source),
        "opaque_reason": None
        if record.opaque_reason is None
        else _todo_to_json(record.opaque_reason),
        "base_name": record.base_name,
        "anon_parent": record.anon_parent,
        "anon_member": record.anon_member,
    }


def _record_from_json(obj: object) -> Record:
    o = _obj(obj, "record")
    kind = _str(o, "kind")
    if kind not in _RECORD_KINDS:
        raise ValueError(f"unknown record kind {kind!r}")
    reason = o.get("opaque_reason")
    return Record(
        id=_str(o, "id"),
        name=_str(o, "name"),
        kind=kind,
        size=_int(o, "size"),
        align=_int(o, "align"),
        fields=[_field_from_json(f) for f in _list(o, "fields")],
        bases=tuple(_as_str(x, "base") for x in _list(o, "bases")),
        source=_source_from_json(o.get("source")),
        opaque_reason=None if reason is None else _todo_from_json(reason),
        base_name=_opt_str(o, "base_name"),
        anon_parent=_opt_str(o, "anon_parent"),
        anon_member=_opt_str(o, "anon_member"),
    )


def _enum_to_json(enum: EnumDef) -> JsonObj:
    return {
        "id": enum.id,
        "name": enum.name,
        "base_name": enum.base_name,
        "underlying": ty_to_json(enum.underlying),
        "values": [[name, value] for name, value in enum.values],
        "flags": enum.flags,
        "source": _source_to_json(enum.source),
    }


def _enum_from_json(obj: object) -> EnumDef:
    o = _obj(obj, "enum")
    underlying = ty_from_json(o.get("underlying"))
    if not isinstance(underlying, IntTy):
        raise ValueError("enum underlying type is not an integer")
    values: list[tuple[str, int]] = []
    for pair in _list(o, "values"):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("enum value is not a pair")
        values.append((_as_str(pair[0], "enumerator"), _as_int(pair[1], "enum value")))
    return EnumDef(
        id=_str(o, "id"),
        name=_str(o, "name"),
        base_name=_str(o, "base_name"),
        underlying=underlying,
        values=values,
        flags=_bool(o, "flags"),
        source=_source_from_json(o.get("source")),
    )


def _obj(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{what} is not an object")
    return value


def _list(o: dict[str, object], key: str) -> list[object]:
    value = o.get(key)
    if not isinstance(value, list):
        raise ValueError(f"{key} is not a list")
    return value


def _str(o: dict[str, object], key: str) -> str:
    return _as_str(o.get(key), key)


def _opt_str(o: dict[str, object], key: str) -> str | None:
    value = o.get(key)
    return None if value is None else _as_str(value, key)


def _int(o: dict[str, object], key: str) -> int:
    return _as_int(o.get(key), key)


def _bool(o: dict[str, object], key: str) -> bool:
    value = o.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{key} is not a boolean")
    return value


def _as_str(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} is not a string")
    return value


def _as_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} is not an integer")
    return value
