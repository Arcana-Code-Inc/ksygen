"""Model -> output plan: items, padding and bit gaps, signed bit-fields, unions, names, order.

The plan holds every decision about what the ``.ksy`` says; :mod:`ksygen.ksy_writer` only
writes it. Offsets and sizes come from the Model; nothing here recomputes a layout.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from ksygen import naming
from ksygen.diagnostics import Diagnostic, KsygenError
from ksygen.model import (
    BoolTy,
    BytesTy,
    CharTy,
    EnumRef,
    Field,
    FloatTy,
    IntTy,
    Module,
    PointerTy,
    Record,
    RecordRef,
    SourceLoc,
    Todo,
    Ty,
    check_invariants,
)

Endian = Literal["le", "be"]

TODO_UNION = "keep the member that applies"


@dataclass(frozen=True, slots=True)
class TypeRef:
    """A reference to a record, resolved to its type id at the end of planning."""

    record_id: str


@dataclass(slots=True)
class PlanItem:
    id: str
    type: str | TypeRef | None = None
    size: int | None = None
    encoding: str | None = None
    enum: str | None = None
    repeat: Literal["expr", "eos"] | None = None
    repeat_expr: int | None = None
    pos: int | None = None
    value: str | None = None
    doc: str | None = None
    orig_id: str | None = None
    role: str | None = None
    todos: list[Todo] = field(default_factory=list)
    source: SourceLoc | None = None


@dataclass(slots=True)
class PlanType:
    record_id: str
    id: str = ""
    doc: str | None = None
    seq: list[PlanItem] = field(default_factory=list)
    instances: list[PlanItem] = field(default_factory=list)


@dataclass(slots=True)
class PlanEnumValue:
    value: int
    id: str
    todos: list[Todo] = field(default_factory=list)


@dataclass(slots=True)
class PlanEnum:
    enum_id: str
    id: str
    values: list[PlanEnumValue] = field(default_factory=list)


@dataclass(slots=True)
class Plan:
    meta_id: str
    title: str
    endian: Endian
    encoding: str | None
    ks_version: str | None
    root: PlanType
    types: list[PlanType]
    enums: list[PlanEnum]
    diagnostics: list[Diagnostic]
    # (record id, member name) -> the id of the item that holds it; for tests, never written
    members: dict[tuple[str, str], str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PlanOptions:
    strip_prefixes: tuple[str, ...] = ("m_",)
    encoding: str = "UTF-8"
    endian: Endian = "le"
    meta_id: str | None = None


def build(module: Module, options: PlanOptions) -> Plan:
    problems = check_invariants(module)
    if problems:
        raise KsygenError(
            [Diagnostic.of("internal", f"layout model check failed: {p}") for p in problems]
        )
    return _Planner(module, options).run()


def utf16_label(endian: Endian) -> str:
    return "UTF-16LE" if endian == "le" else "UTF-16BE"


# ArcanaDiff reads at most this many items of one repeat.
READER_REPEAT_LIMIT = 1_000_000


class _Planner:
    def __init__(self, module: Module, options: PlanOptions) -> None:
        self.module = module
        self.options = options
        self.enum_ids: dict[str, str] = {}
        self.member_ids: dict[tuple[str, str], str] = {}
        self.uses_meta_encoding = False
        self.uses_utf16 = False
        self.uses_bitfields = False

    # -- top level ---------------------------------------------------------------------

    def run(self) -> Plan:
        module = self.module
        self._name_enums()
        root_record = module.records[module.root]
        planned: dict[str, PlanType] = {}
        for record in module.records.values():
            if record.kind == "opaque" and record.id != module.root:
                continue
            planned[record.id] = self._plan_record(record)
        type_ids = self._name_types(planned)
        for plan_type in planned.values():
            plan_type.id = type_ids[plan_type.record_id]
            for item in [*plan_type.seq, *plan_type.instances]:
                if isinstance(item.type, TypeRef):
                    item.type = type_ids[item.type.record_id]
        root = planned.pop(module.root)
        types = list(planned.values())
        enums = self._plan_enums()
        diagnostics = self._diagnostics(root, types, enums)
        return Plan(
            meta_id=root.id,
            title=root_record.name,
            endian=self.options.endian,
            encoding=self.options.encoding if self.uses_meta_encoding else None,
            ks_version="0.11" if self.uses_utf16 else None,
            root=root,
            types=types,
            enums=enums,
            diagnostics=diagnostics,
            members=dict(self.member_ids),
        )

    # -- names -------------------------------------------------------------------------

    def _name_types(self, planned: dict[str, PlanType]) -> dict[str, str]:
        module = self.module
        root_id = self.options.meta_id
        scope = naming.Scope()
        names: dict[str, str] = {}
        if root_id is not None:
            names[module.root] = scope.take(root_id)

        def name_of(record: Record) -> str:
            if record.id in names:
                return names[record.id]
            if record.base_name is not None:
                wanted = naming.type_id(record.base_name)
            else:
                parent = module.records.get(record.anon_parent or "")
                member = record.anon_member or "anon"
                member_id = self.member_ids.get((record.anon_parent or "", member))
                if member_id is None:
                    member_id = naming.field_id(member, self.options.strip_prefixes)
                prefix = name_of(parent) if parent is not None else "anon"
                wanted = f"{prefix}_{member_id}"
            names[record.id] = scope.take(wanted)
            return names[record.id]

        for record_id in planned:
            name_of(module.records[record_id])
        return names

    def _name_enums(self) -> None:
        scope = naming.Scope()
        for enum in self.module.enums.values():
            self.enum_ids[enum.id] = scope.take(naming.type_id(enum.base_name))

    # -- records -----------------------------------------------------------------------

    def _plan_record(self, record: Record) -> PlanType:
        plan_type = PlanType(record_id=record.id, doc=_type_doc(record))
        scope = naming.Scope()
        if record.kind == "opaque":
            reason = record.opaque_reason or Todo("opaque", f"{record.name} is not read")
            plan_type.seq.append(
                PlanItem(
                    id=scope.take("data"),
                    size=record.size,
                    role="opaque",
                    todos=[reason],
                    source=record.source,
                )
            )
            return plan_type
        if record.kind == "union":
            for index, fld in enumerate(record.fields):
                items, extra = self._field_items(record, fld, index, scope)
                for item in items:
                    item.pos = 0
                plan_type.instances.extend(items)
                plan_type.instances.extend(extra)
            return plan_type
        self._plan_struct(record, plan_type, scope)
        return plan_type

    def _plan_struct(self, record: Record, plan_type: PlanType, scope: naming.Scope) -> None:
        cursor = 0
        previous: str | None = None
        for index, fld in enumerate(record.fields):
            plan_type.seq.extend(self._gap(cursor, fld.offset_bits, previous, fld, scope))
            items, instances = self._field_items(record, fld, index, scope)
            plan_type.seq.extend(items)
            plan_type.instances.extend(instances)
            previous = self.member_ids[(record.id, _member_key(fld, index))]
            cursor = fld.offset_bits + fld.size_bits
        last = record.fields[-1] if record.fields else None
        if last is None or not last.flexible:
            plan_type.seq.extend(self._gap(cursor, record.size * 8, previous, None, scope))

    def _gap(
        self,
        cursor: int,
        target: int,
        previous: str | None,
        following: Field | None,
        scope: naming.Scope,
    ) -> list[PlanItem]:
        """Padding items for the bits from ``cursor`` to ``target``."""
        items: list[PlanItem] = []
        gap = target - cursor
        if gap <= 0:
            return items
        if cursor % 8:
            bits = min(gap, 8 - cursor % 8)
            items.append(PlanItem(id=scope.take(f"pad_bits_after_{previous}"), type=f"b{bits}le"))
            cursor += bits
            gap -= bits
            if gap == 0:
                return items
        whole = (target - cursor) // 8
        if whole:
            if previous is not None:
                name = f"pad_after_{previous}"
            elif following is not None:
                name = f"pad_before_{self._wanted_id(following)}"
            else:
                name = "pad_end"
            if following is None:
                name = "pad_end"
            items.append(PlanItem(id=scope.take(name), size=whole))
            cursor += whole * 8
        rest = target - cursor
        if rest and following is not None:
            items.append(
                PlanItem(
                    id=scope.take(f"pad_bits_before_{self._wanted_id(following)}"),
                    type=f"b{rest}le",
                )
            )
        return items

    def _wanted_id(self, fld: Field) -> str:
        return naming.field_id(fld.name, self.options.strip_prefixes)

    # -- items -------------------------------------------------------------------------

    def _field_items(
        self, record: Record, fld: Field, index: int, scope: naming.Scope
    ) -> tuple[list[PlanItem], list[PlanItem]]:
        """The items for one field, and any value instances it needs."""
        wanted = self._wanted_id(fld)
        doc = _item_doc(fld)
        todos = list(fld.todos)
        role = fld.role
        signed_bits = fld.bitfield and isinstance(fld.ty, IntTy) and fld.ty.signed
        item = PlanItem(id="", doc=doc, source=fld.source)

        if fld.bitfield:
            self.uses_bitfields = True
            item.type = f"b{fld.size_bits}le"
            if isinstance(fld.ty, EnumRef):
                item.enum = self.enum_ids[fld.ty.id]
        elif fld.flexible:
            self._element(item, fld.ty, todos, fld.name)
            item.repeat = "eos"
            todos.append(
                Todo(
                    "flexible-array",
                    f"{fld.name} is a flexible array member; the element count is not in the type",
                )
            )
        elif fld.dims:
            self._array(item, fld, todos)
        else:
            self._element(item, fld.ty, todos, fld.name)
        if role is not None:
            item.role = role

        if signed_bits:
            raw_id = scope.take(f"{wanted}_raw")
            value_id = scope.take(wanted)
            item.id = raw_id
            item.orig_id = fld.name
            item.todos = todos
            width = fld.size_bits
            half, full = 1 << (width - 1), 1 << width
            expr = f"{raw_id} >= {half} ? {raw_id} - {full} : {raw_id}"
            instance = PlanItem(id=value_id, value=expr, doc=doc, source=fld.source)
            if value_id != fld.name:
                instance.orig_id = fld.name
            self.member_ids[(record.id, _member_key(fld, index))] = value_id
            return [item], [instance]

        item.id = scope.take(wanted)
        if item.id != fld.name:
            item.orig_id = fld.name
        item.todos = todos
        self.member_ids[(record.id, _member_key(fld, index))] = item.id
        return [item], []

    def _element(self, item: PlanItem, ty: Ty, todos: list[Todo], name: str) -> None:
        """Fill ``item`` for one element of type ``ty`` (``name`` is the source name)."""
        match ty:
            case IntTy(bytes=n, signed=s) | CharTy(bytes=n, signed=s):
                item.type = f"{'s' if s else 'u'}{n}"
            case FloatTy(bytes=n):
                item.type = f"f{n}"
            case BoolTy(bytes=n):
                item.type = f"u{n}"
            case EnumRef(id=enum_id):
                enum = self.module.enums[enum_id]
                item.type = f"{'s' if enum.underlying.signed else 'u'}{enum.underlying.bytes}"
                item.enum = self.enum_ids[enum_id]
            case PointerTy(bytes=n):
                item.type = f"u{n}"
                if item.role is None:
                    item.role = "pointer"
            case BytesTy(size=n):
                item.size = n
                item.role = "opaque"
            case RecordRef(id=record_id):
                target = self.module.records[record_id]
                if target.kind == "opaque":
                    item.size = target.size
                    item.role = "opaque"
                    todos.append(
                        target.opaque_reason or Todo("opaque", f"{target.name} is not read")
                    )
                elif target.kind == "union":
                    item.type = TypeRef(record_id)
                    item.size = target.size
                    item.role = "union"
                    todos.append(Todo("union", f"{name} is a union: {TODO_UNION}"))
                else:
                    item.type = TypeRef(record_id)

    def _array(self, item: PlanItem, fld: Field, todos: list[Todo]) -> None:
        count = fld.count
        ty = fld.ty
        if isinstance(ty, IntTy) and ty.bytes == 1 and not ty.signed:
            item.size = count
            return
        if isinstance(ty, CharTy):
            if ty.bytes == 1:
                item.type = "strz"
                item.size = count
                self.uses_meta_encoding = True
                return
            if ty.bytes == 2:
                item.type = "strz"
                item.size = 2 * count
                item.encoding = utf16_label(self.options.endian)
                self.uses_utf16 = True
                return
            item.size = ty.bytes * count
            item.role = "opaque"
            todos.append(
                Todo(
                    "wchar-utf32",
                    f"{fld.name} holds {ty.bytes}-byte characters (UTF-32), "
                    "which are kept as bytes",
                )
            )
            return
        if isinstance(ty, BytesTy):
            item.size = ty.size * count
            item.role = "opaque"
            return
        if isinstance(ty, RecordRef) and self.module.records[ty.id].kind == "opaque":
            target = self.module.records[ty.id]
            item.size = target.size * count
            item.role = "opaque"
            todos.append(target.opaque_reason or Todo("opaque", f"{target.name} is not read"))
            return
        self._element(item, ty, todos, fld.name)
        item.repeat = "expr"
        item.repeat_expr = count
        if count > READER_REPEAT_LIMIT:
            todos.append(
                Todo(
                    "large-repeat",
                    f"{fld.name} has {count} items; ArcanaDiff reads at most "
                    f"{READER_REPEAT_LIMIT} items of one repeat",
                )
            )

    # -- enums -------------------------------------------------------------------------

    def _plan_enums(self) -> list[PlanEnum]:
        result: list[PlanEnum] = []
        for enum in self.module.enums.values():
            names = [name for name, _ in enum.values]
            ids = naming.enumerator_ids(enum.base_name, names)
            plan_enum = PlanEnum(enum_id=enum.id, id=self.enum_ids[enum.id])
            scope = naming.Scope()
            by_value: dict[int, PlanEnumValue] = {}
            first_name: dict[int, str] = {}
            for (name, value), wanted in zip(enum.values, ids, strict=True):
                if value in by_value:
                    by_value[value].todos.append(
                        Todo("enum-alias", f"{name} has the same value as {first_name[value]}")
                    )
                    continue
                entry = PlanEnumValue(value=value, id=scope.take(wanted))
                by_value[value] = entry
                first_name[value] = name
                plan_enum.values.append(entry)
            result.append(plan_enum)
        return result

    # -- diagnostics -------------------------------------------------------------------

    def _diagnostics(
        self, root: PlanType, types: Sequence[PlanType], enums: Sequence[PlanEnum]
    ) -> list[Diagnostic]:
        result: list[Diagnostic] = []
        if self.options.endian == "be" and self.uses_bitfields:
            result.append(
                Diagnostic.of(
                    "endian-bits",
                    "the template is big-endian (--endian be), but bit-fields keep the "
                    "target's little-endian bit order (b<n>le)",
                )
            )
        for plan_type in [root, *types]:
            for item in [*plan_type.seq, *plan_type.instances]:
                for todo in item.todos:
                    result.append(_todo_diagnostic(todo, item.source, f"{plan_type.id}.{item.id}"))
        for plan_enum in enums:
            source = self.module.enums[plan_enum.enum_id].source
            for value in plan_enum.values:
                for todo in value.todos:
                    result.append(_todo_diagnostic(todo, source, f"{plan_enum.id}.{value.id}"))
        return result


def _todo_diagnostic(todo: Todo, source: SourceLoc | None, item: str) -> Diagnostic:
    if source is None:
        return Diagnostic.of(todo.code, todo.message, item=item)
    return Diagnostic.of(
        todo.code, todo.message, file=source.file, line=source.line, column=source.column, item=item
    )


def _member_key(fld: Field, index: int) -> str:
    return fld.name if fld.name else f"#{index}"


def _type_doc(record: Record) -> str:
    if record.source is None:
        return record.name
    return f"{record.name}, {record.source.file}:{record.source.line}"


def _item_doc(fld: Field) -> str | None:
    parts: list[str] = []
    if fld.source is not None:
        parts.append(f"{fld.source.file}:{fld.source.line}")
    parts.extend(fld.notes)
    if len(fld.dims) > 1:
        parts.append("".join(f"[{d}]" for d in fld.dims) + " row-major")
    return "; ".join(parts) if parts else None
