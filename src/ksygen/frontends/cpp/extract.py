"""Cursor walk -> Model: records, fields, enums, and diagnostics about source constructs.

Runs inside the worker process. Every size, alignment, and offset comes from libclang.
"""

from __future__ import annotations

import ctypes
import ntpath
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any

from ksygen.diagnostics import Diagnostic, KsygenError, fail
from ksygen.limits import Limits
from ksygen.model import (
    BoolTy,
    BytesTy,
    CharTy,
    EnumDef,
    EnumRef,
    Field,
    FloatTy,
    IntTy,
    Module,
    PointerTy,
    Record,
    RecordKind,
    RecordRef,
    SourceLoc,
    Todo,
    Ty,
    is_flag_values,
)

Cursor = Any  # clang.cindex.Cursor (the bindings are untyped)
CType = Any  # clang.cindex.Type

_UNNAMED = ("(unnamed", "(anonymous")
_TAG_KEYWORDS = re.compile(r"^(?:struct|union|class|enum)\s+")


@dataclass(slots=True)
class Resolved:
    ty: Ty
    dims: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    todos: list[Todo] = field(default_factory=list)
    role: str | None = None
    flexible: bool = False
    elem_bits: int | None = None


@dataclass(slots=True)
class BaseProbe:
    """One probe of the offset of an ancestor's fields in a derived record."""

    name: str
    expression: str
    anchor_bits: int
    record_id: str
    fields: list[Field]


@dataclass(frozen=True, slots=True)
class PathMap:
    """How file paths become the labels written in output."""

    source_root: str
    builtin_dir: str | None
    virtual: dict[str, str]


class Extractor:
    def __init__(
        self,
        cindex: ModuleType,
        tu: Any,
        *,
        target: str,
        triple: str,
        paths: PathMap,
        limits: Limits,
        stl: dict[str, Any] | None = None,
        type_map: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.ci = cindex
        self.type_map = type_map or {}
        self.tu = tu
        self.target = target
        self.triple = triple
        self.paths = paths
        self.limits = limits
        self.stl_name: str | None = None if stl is None else str(stl["name"])
        self.CK = cindex.CursorKind
        self.TK = cindex.TypeKind
        self.records: dict[str, Record] = {}
        self.enums: dict[str, EnumDef] = {}
        self.diagnostics: list[Diagnostic] = []
        self.base_probes: list[BaseProbe] = []
        self._path_warned: set[str] = set()
        self._label_cache: dict[str, str] = {}
        lib = cindex.conf.lib
        self._is_anonymous_record = lib.clang_Cursor_isAnonymousRecordDecl
        self._is_anonymous_record.argtypes = [cindex.Cursor]
        self._is_anonymous_record.restype = ctypes.c_uint
        self._specialized_template = lib.clang_getSpecializedCursorTemplate
        self._specialized_template.argtypes = [cindex.Cursor]
        self._specialized_template.restype = cindex.Cursor
        self._is_virtual_base = lib.clang_isVirtualBase
        self._is_virtual_base.argtypes = [cindex.Cursor]
        self._is_virtual_base.restype = ctypes.c_uint
        self._scope_kinds = (
            self.CK.NAMESPACE,
            self.CK.STRUCT_DECL,
            self.CK.CLASS_DECL,
            self.CK.UNION_DECL,
            self.CK.ENUM_DECL,
            self.CK.CLASS_TEMPLATE,
            self.CK.CLASS_TEMPLATE_PARTIAL_SPECIALIZATION,
        )
        self.pointer_bytes, self.wchar_signed = self._probes()

    # -- entry -------------------------------------------------------------------------

    def run(self, root: str, extra: list[str]) -> Module:
        root_type = self._find_record(root)
        root_id = self._record(root_type, depth=1)
        extra_ids: list[str] = []
        for name in extra:
            extra_id = self._record(self._find_record(name), depth=1)
            if extra_id != root_id and extra_id not in extra_ids:
                extra_ids.append(extra_id)
        return Module(
            target=self.target,
            triple=self.triple,
            root=root_id,
            records=self.records,
            enums=self.enums,
            diagnostics=self.diagnostics,
            extra_roots=extra_ids,
        )

    # -- probes ------------------------------------------------------------------------

    def _probes(self) -> tuple[int, bool]:
        pointer_bytes = 8
        wchar_signed = False
        for cursor in self.tu.cursor.get_children():
            if cursor.kind == self.CK.TYPEDEF_DECL and cursor.spelling == "__ksygen_pointer_t":
                pointer_bytes = cursor.underlying_typedef_type.get_size()
            elif cursor.kind == self.CK.ENUM_DECL and cursor.spelling == "__ksygen_probe_values":
                for constant in cursor.get_children():
                    if constant.spelling == "__ksygen_wchar_signed":
                        wchar_signed = constant.enum_value == 1
        return pointer_bytes, wchar_signed

    # -- finding types -----------------------------------------------------------------

    def _find_record(self, name: str) -> CType:
        wanted = name.strip()
        if wanted.startswith("::"):
            wanted = wanted[2:]
        exact: dict[str, CType] = {}
        by_last: dict[str, CType] = {}
        for qualified, ty in self._named_records():
            key = ty.get_canonical().spelling
            if qualified == wanted or _normalize_spelling(key) == _normalize_spelling(wanted):
                exact.setdefault(key, ty)
            elif "::" not in wanted and qualified.rsplit("::", 1)[-1] == wanted:
                by_last.setdefault(key, ty)
        matches = exact or by_last
        if not matches:
            raise fail("root-not-found", f"type {name!r} is not defined in the input")
        if len(matches) > 1:
            names = ", ".join(sorted(self._display(t.get_canonical()) for t in matches.values()))
            raise fail("root-not-found", f"type {name!r} is ambiguous: {names}")
        return next(iter(matches.values())).get_canonical()

    def _named_records(self) -> Iterator[tuple[str, CType]]:
        """Every record definition and every typedef of a record, with its qualified name."""
        stack = [(self.tu.cursor, "")]
        record_kinds = (self.CK.STRUCT_DECL, self.CK.CLASS_DECL, self.CK.UNION_DECL)
        while stack:
            parent, prefix = stack.pop()
            for cursor in parent.get_children():
                kind = cursor.kind
                if kind == self.CK.NAMESPACE:
                    name = cursor.spelling
                    stack.append((cursor, f"{prefix}{name}::" if name else prefix))
                elif kind == self.CK.LINKAGE_SPEC:
                    stack.append((cursor, prefix))
                elif kind in record_kinds:
                    if cursor.spelling.startswith("__ksygen_"):
                        continue
                    if cursor.is_definition():
                        canonical = cursor.type.get_canonical()
                        if not any(u in canonical.spelling for u in _UNNAMED):
                            yield prefix + cursor.spelling, canonical
                        stack.append((cursor, f"{prefix}{cursor.spelling}::"))
                elif kind in (self.CK.TYPEDEF_DECL, self.CK.TYPE_ALIAS_DECL):
                    if cursor.spelling.startswith("__ksygen_"):
                        continue
                    canonical = cursor.underlying_typedef_type.get_canonical()
                    if canonical.kind == self.TK.RECORD:
                        yield prefix + cursor.spelling, canonical

    # -- records -----------------------------------------------------------------------

    def _record(
        self,
        ty: CType,
        *,
        depth: int,
        anon_parent: str | None = None,
        anon_member: str | None = None,
        use: Cursor | None = None,
    ) -> str:
        canonical = ty.get_canonical()
        decl = canonical.get_declaration()
        unnamed = _is_unnamed(canonical.spelling)
        if unnamed and anon_parent is not None:
            record_id = f"{anon_parent}::(anonymous {anon_member})"
        else:
            record_id = canonical.spelling
        if record_id in self.records:
            return record_id
        if depth > self.limits.nesting_depth:
            raise self._limit(f"records are nested deeper than {self.limits.nesting_depth}", use)
        if len(self.records) >= self.limits.records:
            raise self._limit(
                f"more than {self.limits.records} records are reached from the root", use
            )
        size = canonical.get_size()
        if size < 0 or not decl.is_definition():
            where = use if use is not None else decl
            raise fail(
                "incomplete-type",
                f"{self._display(canonical)} has no definition, so it cannot be laid out",
                **self._where(where),
            )
        kind: RecordKind = "union" if decl.kind == self.CK.UNION_DECL else "struct"
        record = Record(
            id=record_id,
            name=self._display(canonical)
            if not unnamed or anon_parent is None
            else self._anon_display(anon_parent, anon_member),
            kind=kind,
            size=size,
            align=canonical.get_align(),
            source=self._loc(decl),
            base_name=None if unnamed and anon_parent is not None else _base_name(canonical),
            anon_parent=anon_parent if unnamed else None,
            anon_member=anon_member if unnamed else None,
        )
        self.records[record_id] = record
        entry = self._map_entry(decl)
        if entry is not None and entry["kind"] in ("opaque", "fields"):
            self._map_record(record, canonical, entry, depth)
            return record_id
        if self._is_std_class(decl):
            record.kind = "opaque"
            record.opaque_reason = self._std_reason(record)
            return record_id
        chain, dynamic, reason = self._class_info(decl, record.name, canonical)
        if reason is None and chain and unnamed:
            reason = Todo("inheritance", f"{record.name} is unnamed and has a base class")
        if reason is not None:
            record.kind = "opaque"
            record.opaque_reason = reason
            return record_id
        fields = self._fields(canonical, record, depth)
        if chain:
            fields = self._inherited(canonical, record, chain, fields, depth)
            if record.kind == "opaque":
                return record_id
        if dynamic:
            fields.insert(0, self._vptr(record, decl))
        fields.sort(key=lambda f: f.offset_bits)
        record.fields = fields
        if len(record.fields) > self.limits.fields_per_record:
            raise self._limit(
                f"{record.name} has more than {self.limits.fields_per_record} fields", decl
            )
        return record_id

    # -- standard library --------------------------------------------------------------

    def _is_std_class(self, decl: Cursor) -> bool:
        """A class of the standard library other than the templates ksygen lays out."""
        template = self._specialized_template(decl)
        named = decl if template is None or template.kind.is_invalid() else template
        parts = self._qualified(named).split("::")
        if parts[0] != "std":
            return False
        name = "::".join(p for p in parts if not p.startswith("__"))  # inline namespaces
        return name not in _LAID_OUT_STD

    def _std_reason(self, record: Record) -> Todo:
        if self.stl_name is not None:
            return Todo(
                "stl-container",
                f"{record.name} is kept as bytes; its size ({record.size}) is assumed from the "
                f"{self.stl_name} STL model",
            )
        return Todo(
            "stl-container",
            f"{record.name} is a standard library class, kept as bytes ({record.size} bytes)",
        )

    # -- inheritance -------------------------------------------------------------------

    def _class_info(
        self, decl: Cursor, name: str, instance: CType | None = None
    ) -> tuple[list[tuple[CType, bool]], bool, Todo | None]:
        """The ancestors that hold data (nearest first, each with whether its members can be
        named from outside), whether the class is dynamic, and a reason to keep it as bytes
        (a virtual base, or more than one base that holds data, at any level).

        A base holds data when it has data members, virtual functions, or an ancestor that
        holds data. Bases that hold no data add no fields, so a class whose other bases are
        all empty is laid out like single inheritance."""
        children = list(decl.get_children())
        pattern_children: list[Cursor] = []
        template = self._specialized_template(decl)
        if template is not None and not template.kind.is_invalid():
            pattern_children = list(template.get_children())
        own_virtual = any(
            c.kind in (self.CK.CXX_METHOD, self.CK.DESTRUCTOR) and c.is_virtual_method()
            for c in [*children, *pattern_children]
        )
        specifiers = [c for c in children if c.kind == self.CK.CXX_BASE_SPECIFIER]
        bases: list[tuple[Cursor, CType | None]] = [(c, c.type.get_canonical()) for c in specifiers]
        if not specifiers and template is not None and not template.kind.is_invalid():
            # An implicit instantiation does not list its bases: take them from the template.
            bases = [
                (c, self._instance_base(c, template, instance or decl.type))
                for c in pattern_children
                if c.kind == self.CK.CXX_BASE_SPECIFIER
            ]
        holders: list[tuple[Cursor, CType, list[tuple[CType, bool]], bool]] = []
        for base, base_type in bases:
            if self._is_virtual_base(base):
                return (
                    [],
                    own_virtual,
                    Todo("inheritance", f"{name} has a virtual base class, so it is kept as bytes"),
                )
            if base_type is None or base_type.kind != self.TK.RECORD:
                return (
                    [],
                    own_virtual,
                    Todo(
                        "inheritance",
                        f"{name}: the base class {base.type.spelling} depends on template "
                        "arguments in a way ksygen cannot read, so it is kept as bytes",
                    ),
                )
            base_name = self._display(base_type)
            if self._is_std_class(base_type.get_declaration()):
                return (
                    [],
                    own_virtual,
                    Todo(
                        "stl-container",
                        f"{name} has the base class {base_name}, a standard library class, "
                        "so it is kept as bytes",
                    ),
                )
            base_chain, base_dynamic, base_reason = self._class_info(
                base_type.get_declaration(), base_name, base_type
            )
            if base_reason is not None:
                return (
                    [],
                    own_virtual,
                    Todo(
                        "inheritance",
                        f"{name} has the base class {base_name}, which is kept as bytes "
                        f"({base_reason.message})",
                    ),
                )
            if base_dynamic or base_chain or list(base_type.get_fields()):
                holders.append((base, base_type, base_chain, base_dynamic))
        if len(holders) > 1:
            names = ", ".join(self._display(t) for _, t, _, _ in holders)
            return (
                [],
                own_virtual,
                Todo(
                    "inheritance",
                    f"{name} has more than one base class with data members or virtual "
                    f"functions ({names}), kept as bytes",
                ),
            )
        if not holders:
            return [], own_virtual, None
        base, base_type, base_chain, base_dynamic = holders[0]
        public = self._is_public(base)
        chain = [(base_type, public), *((t, public and p) for t, p in base_chain)]
        return chain, own_virtual or base_dynamic, None

    def _instance_base(self, specifier: Cursor, template: Cursor, instance: CType) -> CType | None:
        """The base class of an instantiation, from the template's base specifier: a type that
        does not depend on the arguments, or a type parameter of a primary template."""
        written = specifier.type.get_canonical()
        if written.kind == self.TK.RECORD:
            return written
        if template.kind != self.CK.CLASS_TEMPLATE:
            return None
        refs = [c for c in specifier.get_children() if c.kind == self.CK.TYPE_REF]
        if len(refs) != 1 or refs[0].referenced is None:
            return None
        parameter = refs[0].referenced
        if parameter.kind != self.CK.TEMPLATE_TYPE_PARAMETER:
            return None
        if specifier.type.spelling != parameter.spelling and not specifier.type.spelling.endswith(
            f" {parameter.spelling}"
        ):
            return None
        parameters = [
            c
            for c in template.get_children()
            if c.kind
            in (
                self.CK.TEMPLATE_TYPE_PARAMETER,
                self.CK.TEMPLATE_NON_TYPE_PARAMETER,
                self.CK.TEMPLATE_TEMPLATE_PARAMETER,
            )
        ]
        index = next((i for i, c in enumerate(parameters) if c == parameter), None)
        canonical = instance.get_canonical()
        if index is None or index >= canonical.get_num_template_arguments():
            return None
        argument = canonical.get_template_argument_type(index).get_canonical()
        return argument if argument.kind == self.TK.RECORD else None

    def _inherited(
        self,
        canonical: CType,
        record: Record,
        chain: list[tuple[CType, bool]],
        own: list[Field],
        depth: int,
    ) -> list[Field]:
        """Add the fields of the ancestors. Their offsets are relative to the ancestor until
        the worker's probe pass reads the ancestor's offset in this record."""
        shadow = {f.name for f in own if f.name}
        fields = list(own)
        for ancestor, public in chain:
            ancestor_name = self._display(ancestor)
            inherited = self._fields(ancestor, record, depth, public=public)
            for fld in inherited:
                fld.notes = (*fld.notes, f"base {ancestor_name}")
                if fld.name in shadow:
                    fld.member = None
            if inherited:
                anchor = next(
                    (
                        f
                        for f in inherited
                        if not f.bitfield
                        and not f.flexible
                        and f.name
                        and f.name not in shadow
                        and not f.name.startswith("anon_")
                    ),
                    None,
                )
                if anchor is None:
                    record.kind = "opaque"
                    record.opaque_reason = Todo(
                        "inheritance",
                        f"{record.name}: the offset of the base class {ancestor_name} "
                        "cannot be read, so the type is kept as bytes",
                    )
                    record.fields = []
                    return []
                self.base_probes.append(
                    BaseProbe(
                        name=f"__ksygen_base_{len(self.base_probes)}",
                        expression=f"__builtin_offsetof(::{canonical.spelling}, {anchor.name})",
                        anchor_bits=anchor.offset_bits,
                        record_id=record.id,
                        fields=inherited,
                    )
                )
                fields.extend(inherited)
            shadow |= {f.name for f in inherited if f.name}
        return fields

    def _vptr(self, record: Record, decl: Cursor) -> Field:
        return Field(
            name="vptr",
            offset_bits=0,
            size_bits=self.pointer_bytes * 8,
            ty=PointerTy(self.pointer_bytes),
            source=self._loc(decl),
            notes=("vptr",),
            role="vptr",
            todos=(
                Todo(
                    "virtual",
                    f"{record.name} has virtual functions; vptr is the address of its "
                    "virtual function table",
                ),
            ),
        )

    def apply_base_offsets(self, values: dict[str, int] | None) -> None:
        """Move inherited fields to their place, from the probe pass (byte offsets of the
        anchors). ``None`` means the probe pass failed: those records are kept as bytes."""
        failed: set[str] = set()
        for probe in self.base_probes:
            value = None if values is None else values.get(probe.name)
            if value is None:
                failed.add(probe.record_id)
                continue
            shift = value * 8 - probe.anchor_bits
            for fld in probe.fields:
                fld.offset_bits += shift
        for record in self.records.values():
            if record.id in failed:
                record.kind = "opaque"
                record.fields = []
                record.opaque_reason = Todo(
                    "inheritance",
                    f"{record.name}: the offsets of its base classes cannot be read, "
                    "so it is kept as bytes",
                )
            else:
                record.fields.sort(key=lambda f: f.offset_bits)
        self.base_probes = []

    def probe_source(self) -> str:
        """C++ that makes libclang compute the probes (appended to the main file)."""
        if not self.base_probes:
            return ""
        lines = ["enum __ksygen_base_probes : unsigned long long {"]
        lines.extend(f"  {p.name} = {p.expression}," for p in self.base_probes)
        lines.append("};")
        return "\n".join(lines) + "\n"

    def _anon_display(self, parent: str, member: str | None) -> str:
        parent_record = self.records.get(parent)
        parent_name = parent_record.name if parent_record is not None else parent
        return f"{parent_name}::{member}"

    def _fields(
        self,
        record_type: CType,
        record: Record,
        depth: int,
        offset_bits: int = 0,
        *,
        public: bool = True,
    ) -> list[Field]:
        """The fields of a record type, in offset order (declaration order within a union).

        ``Type.get_fields`` is used, not the cursor's children: it also lists the members of
        implicit template instantiations and the unnamed fields of anonymous members.
        """
        fields: list[Field] = []
        for child in record_type.get_fields():
            fields.extend(self._field(child, record, depth, offset_bits, public=public))
        fields.sort(key=lambda f: f.offset_bits)
        return fields

    def _field(
        self, cursor: Cursor, record: Record, depth: int, base_bits: int, *, public: bool
    ) -> list[Field]:
        offset = cursor.get_field_offsetof()
        if offset < 0:
            raise fail(
                "incomplete-type",
                f"the offset of {cursor.spelling or 'a member'} in {record.name} is not known",
                **self._where(cursor),
            )
        offset += base_bits
        visible = public and self._is_public(cursor)
        if cursor.is_bitfield():
            if not cursor.spelling or _is_unnamed(cursor.spelling):
                return []  # unnamed bit-fields and :0 are gaps
            bitfield = self._bitfield(cursor, offset)
            bitfield.member = cursor.spelling if visible else None
            return [bitfield]

        field_type = cursor.type.get_canonical()
        if field_type.kind == self.TK.RECORD and self._is_anonymous_record(
            field_type.get_declaration()
        ):
            inner = field_type.get_declaration()
            inner_kind = "union" if inner.kind == self.CK.UNION_DECL else "struct"
            if inner_kind == record.kind:
                return self._fields(field_type, record, depth, offset, public=visible)
            member = f"anon_{inner_kind}"
            record_id = self._record(
                field_type, depth=depth + 1, anon_parent=record.id, anon_member=member, use=cursor
            )
            target = self.records[record_id]
            if not visible:
                for inner_field in target.fields:
                    inner_field.member = None
            return [
                Field(
                    name=member,
                    offset_bits=offset,
                    size_bits=target.size * 8,
                    ty=RecordRef(record_id),
                    source=self._loc(cursor),
                )
            ]

        resolved = self._resolve(cursor.type, cursor, record, depth)
        is_reference = field_type.kind in (self.TK.LVALUEREFERENCE, self.TK.RVALUEREFERENCE)
        count = 1
        for dim in resolved.dims:
            count *= dim
            if count > self.limits.array_elements:
                raise self._limit(
                    f"{cursor.spelling} has more than {self.limits.array_elements} elements", cursor
                )
        if resolved.flexible:
            size_bits = 0
        elif isinstance(resolved.ty, PointerTy) and resolved.elem_bits is not None:
            size_bits = resolved.elem_bits * count
        else:
            size_bits = cursor.type.get_size() * 8
            if size_bits < 0:
                raise fail(
                    "incomplete-type",
                    f"{cursor.spelling} has a type that cannot be laid out",
                    **self._where(cursor),
                )
        return [
            Field(
                name=cursor.spelling,
                offset_bits=offset,
                size_bits=size_bits,
                ty=resolved.ty,
                dims=tuple(resolved.dims),
                flexible=resolved.flexible,
                source=self._loc(cursor),
                notes=tuple(resolved.notes),
                role=resolved.role,  # type: ignore[arg-type]
                todos=tuple(resolved.todos),
                member=cursor.spelling if visible and not is_reference else None,
            )
        ]

    def _is_public(self, cursor: Cursor) -> bool:
        access = cursor.access_specifier
        return access not in (self.ci.AccessSpecifier.PRIVATE, self.ci.AccessSpecifier.PROTECTED)

    def _bitfield(self, cursor: Cursor, offset: int) -> Field:
        canonical = cursor.type.get_canonical()
        notes: list[str] = []
        alias = self._alias_name(cursor.type)
        if alias is not None:
            notes.append(f"typedef {alias}")
        ty: Ty
        if canonical.kind == self.TK.BOOL:
            ty = BoolTy(canonical.get_size())
            notes.append("bool")
        elif canonical.kind == self.TK.ENUM:
            ty = EnumRef(self._enum(canonical, cursor))
        else:
            scalar = self._scalar(canonical)
            if not isinstance(scalar, IntTy | CharTy):
                raise fail(
                    "internal",
                    f"bit-field {cursor.spelling} has an unexpected type {canonical.spelling}",
                    **self._where(cursor),
                )
            ty = IntTy(scalar.bytes, scalar.signed)
        return Field(
            name=cursor.spelling,
            offset_bits=offset,
            size_bits=cursor.get_bitfield_width(),
            ty=ty,
            bitfield=True,
            source=self._loc(cursor),
            notes=tuple(notes),
        )

    # -- types -------------------------------------------------------------------------

    def _resolve(self, written: CType, cursor: Cursor, owner: Record, depth: int) -> Resolved:
        notes: list[str] = []
        alias = self._alias_name(written)
        if alias is not None:
            notes.append(f"typedef {alias}")
        canonical = written.get_canonical()
        dims: list[int] = []
        flexible = False
        element_written = written
        while True:
            kind = canonical.kind
            if kind == self.TK.CONSTANTARRAY:
                dims.append(canonical.element_count)
                element_written = _array_element(element_written, self.TK)
                canonical = canonical.element_type.get_canonical()
            elif kind == self.TK.INCOMPLETEARRAY and not dims and not flexible:
                flexible = True
                element_written = _array_element(element_written, self.TK)
                canonical = canonical.element_type.get_canonical()
            else:
                break
        if alias is None and (dims or flexible):
            element_alias = self._alias_name(element_written)
            if element_alias is not None:
                notes.append(f"typedef {element_alias}")
        entry = self._map_typedef(element_written)
        if entry is not None:
            resolved = self._map_primitive(entry, canonical, cursor)
        else:
            resolved = self._element(canonical, cursor, owner, depth)
        resolved.dims = dims + resolved.dims
        resolved.notes = notes + resolved.notes
        resolved.flexible = flexible
        return resolved

    def _element(self, canonical: CType, cursor: Cursor, owner: Record, depth: int) -> Resolved:
        kind = canonical.kind
        TK = self.TK
        name = cursor.spelling
        if kind == TK.RECORD:
            return self._record_element(canonical, cursor, owner, depth)
        if kind == TK.ENUM:
            if self._qualified(canonical.get_declaration()) == "std::byte":
                return Resolved(IntTy(1, False), notes=["std::byte"])
            return Resolved(EnumRef(self._enum(canonical, cursor)))
        if kind == TK.BOOL:
            return Resolved(BoolTy(canonical.get_size()), notes=["bool"])
        if kind in (TK.POINTER, TK.BLOCKPOINTER, TK.LVALUEREFERENCE, TK.RVALUEREFERENCE):
            what = "reference" if kind in (TK.LVALUEREFERENCE, TK.RVALUEREFERENCE) else "pointer"
            return Resolved(
                PointerTy(self.pointer_bytes),
                notes=["pointer"],
                role="pointer",
                todos=[
                    Todo(
                        "pointer",
                        f"{name} is a {what} ({canonical.spelling}); the value is an address "
                        "in the program that wrote the data",
                    )
                ],
                elem_bits=self.pointer_bytes * 8,
            )
        if kind == TK.MEMBERPOINTER:
            return Resolved(
                BytesTy(canonical.get_size(), "pointer"),
                todos=[
                    Todo(
                        "pointer",
                        f"{name} is a pointer to member ({canonical.spelling}), kept as bytes",
                    )
                ],
            )
        if kind == TK.LONGDOUBLE:
            size = canonical.get_size()
            if size == 8:
                return Resolved(FloatTy(8), notes=["long double"])
            return Resolved(
                BytesTy(size, "long-double"),
                todos=[
                    Todo(
                        "long-double",
                        f"{name} is a {size}-byte long double on this target, kept as bytes",
                    )
                ],
            )
        scalar = self._scalar(canonical)
        if scalar is not None:
            return Resolved(scalar)
        size = canonical.get_size()
        if size <= 0:
            raise fail(
                "incomplete-type",
                f"{name} has a type that cannot be laid out ({canonical.spelling})",
                **self._where(cursor),
            )
        return Resolved(
            BytesTy(size, "unsupported-type"),
            todos=[
                Todo(
                    "unsupported-type",
                    f"{name} has a type ksygen cannot read ({canonical.spelling}), kept as bytes",
                )
            ],
        )

    def _scalar(self, canonical: CType) -> Ty | None:
        TK = self.TK
        kind = canonical.kind
        size = canonical.get_size()
        if kind in (TK.CHAR_S, TK.CHAR_U):
            return CharTy(1, kind == TK.CHAR_S)
        if kind == TK.WCHAR:
            return CharTy(size, self.wchar_signed)
        if kind == TK.CHAR16:
            return CharTy(2, False)
        if kind == TK.CHAR32:
            return CharTy(4, False)
        if canonical.spelling == "char8_t":
            return CharTy(1, False)
        if kind == TK.SCHAR:
            return IntTy(1, True)
        if kind == TK.UCHAR:
            return IntTy(1, False)
        if kind in (TK.SHORT, TK.INT, TK.LONG, TK.LONGLONG) and size in (1, 2, 4, 8):
            return IntTy(size, True)
        if kind in (TK.USHORT, TK.UINT, TK.ULONG, TK.ULONGLONG) and size in (1, 2, 4, 8):
            return IntTy(size, False)
        if kind == TK.FLOAT and size == 4:
            return FloatTy(4)
        if kind == TK.DOUBLE and size == 8:
            return FloatTy(8)
        return None

    def _record_element(
        self, canonical: CType, cursor: Cursor, owner: Record, depth: int
    ) -> Resolved:
        decl = canonical.get_declaration()
        entry = self._map_entry(decl)
        if entry is not None and entry["kind"] == "array":
            return self._map_array(canonical, entry, cursor, owner, depth)
        if entry is not None and entry["kind"] == "ksy":
            resolved = self._map_primitive(entry, canonical, cursor)
            resolved.notes.insert(0, self._display(canonical))
            return resolved
        template = self._template_name(decl)
        if template == "std::array":
            inner = list(canonical.get_fields())
            if len(inner) == 1 and inner[0].type.get_canonical().kind == self.TK.CONSTANTARRAY:
                resolved = self._resolve(inner[0].type, cursor, owner, depth)
                inner_notes = [n for n in resolved.notes if not n.startswith("std::array<")]
                resolved.notes = [self._display(canonical), *inner_notes]
                return resolved
        record_id = self._record(
            canonical,
            depth=depth + 1,
            anon_parent=owner.id,
            anon_member=cursor.spelling,
            use=cursor,
        )
        todos: list[Todo] = []
        if entry is not None and entry["warn"]:
            todos.append(Todo("map-warn", str(entry["warn"])))
        if template == "std::optional":
            todos.append(
                Todo(
                    "stl-container",
                    f"{cursor.spelling} is {self._display(canonical)}: "
                    "value is meaningless when has_value is 0",
                )
            )
        return Resolved(RecordRef(record_id), todos=todos)

    # -- type maps ---------------------------------------------------------------------

    def _map_entry(self, decl: Cursor) -> dict[str, Any] | None:
        """The type-map entry for a record: by template name for a specialization of a class
        template, by qualified name otherwise."""
        if not self.type_map:
            return None
        template = self._specialized_template(decl)
        if template is not None and not template.kind.is_invalid():
            entry = self.type_map.get(self._qualified(template))
            return entry if entry is not None and entry["template_params"] is not None else None
        entry = self.type_map.get(self._qualified(decl))
        return entry if entry is not None and entry["template_params"] is None else None

    def _map_typedef(self, written: CType) -> dict[str, Any] | None:
        """The ``ksy`` entry of the first typedef in the written type that has one."""
        if not self.type_map:
            return None
        ty = written
        for _ in range(64):
            if ty.kind == self.TK.ELABORATED:
                ty = ty.get_named_type()
                continue
            if ty.kind != self.TK.TYPEDEF:
                return None
            decl = ty.get_declaration()
            scope = self._qualified(decl.semantic_parent)
            name = f"{scope}::{decl.spelling}" if scope else str(decl.spelling)
            entry = self.type_map.get(name)
            if entry is not None and entry["kind"] == "ksy" and entry["template_params"] is None:
                return entry
            ty = decl.underlying_typedef_type
        return None

    def _map_primitive(self, entry: dict[str, Any], canonical: CType, cursor: Cursor) -> Resolved:
        """A type written as the entry's primitive, after checking its size on this target."""
        ksy = str(entry["ksy"])
        size = canonical.get_size()
        if size != int(ksy[1:]):
            raise self._map_error(
                entry,
                f"{entry['key']} is {size} bytes on this target, but the map gives it {ksy}",
            )
        ty: Ty = FloatTy(size) if ksy[0] == "f" else IntTy(size, ksy[0] == "s")
        todos = [Todo("map-warn", str(entry["warn"]))] if entry["warn"] else []
        return Resolved(ty, todos=todos)

    def _map_array(
        self, canonical: CType, entry: dict[str, Any], cursor: Cursor, owner: Record, depth: int
    ) -> Resolved:
        """A class template written as ``T a[N]`` from two of its template arguments."""
        decl = canonical.get_declaration()
        element = canonical.get_template_argument_type(entry["element_param"])
        count = decl.get_template_argument_value(entry["count_param"])
        if element.kind == self.TK.INVALID or count <= 0:
            raise self._map_error(
                entry,
                f"{self._display(canonical)}: template argument {entry['element_param']} is "
                f"not a type or argument {entry['count_param']} is not a positive count",
            )
        resolved = self._resolve(element, cursor, owner, depth)
        element_size = element.get_canonical().get_size()
        if canonical.get_size() != count * element_size:
            raise self._map_error(
                entry,
                f"{self._display(canonical)} is {canonical.get_size()} bytes, not {count} "
                f"elements of {element_size} bytes",
            )
        resolved.dims = [count, *resolved.dims]
        resolved.notes = [self._display(canonical), *resolved.notes]
        if entry["warn"]:
            resolved.todos.append(Todo("map-warn", str(entry["warn"])))
        return resolved

    def _map_record(
        self, record: Record, canonical: CType, entry: dict[str, Any], depth: int
    ) -> None:
        """A record from an ``opaque`` or ``fields`` entry. The size and alignment come from
        libclang and must equal the map's; a field's offset comes from libclang too."""
        size, align = canonical.get_size(), canonical.get_align()
        if (size, align) != (entry["size"], entry["align"]):
            raise self._map_error(
                entry,
                f"{record.name} has size {size} and alignment {align} on this target, but the "
                f"map gives size {entry['size']} and alignment {entry['align']}",
            )
        if entry["declare"]:
            record.source = SourceLoc(str(entry["label"]), int(entry["line"]), 1)
        if entry["kind"] == "opaque":
            record.kind = "opaque"
            text = entry["todo"] or f"{record.name} is kept as bytes (from the type map)"
            record.opaque_reason = Todo("opaque", str(text))
            return
        fields: list[Field] = []
        for map_field in entry["fields"]:
            name = str(map_field["name"])
            cursor = self._member(canonical, name)
            offset = canonical.get_offset(name)
            if cursor is None or offset < 0:
                raise self._map_error(entry, f"{record.name} has no field {name}")
            base = offset - cursor.get_field_offsetof()
            (built,) = self._field(cursor, record, depth, base, public=True)
            if map_field["ksy"] is not None and not built.bitfield:
                field_type = cursor.type.get_canonical()
                built.ty = self._map_primitive(
                    {
                        **entry,
                        "key": f"{entry['key']}::{name}",
                        "ksy": map_field["ksy"],
                        "warn": None,
                    },
                    field_type,
                    cursor,
                ).ty
                built.notes = ()
            built.name = name
            built.member = name
            if entry["declare"]:
                built.source = None
            fields.append(built)
        fields.sort(key=lambda f: f.offset_bits)
        record.fields = fields

    def _member(self, record_type: CType, name: str) -> Cursor | None:
        """The field ``name`` of a record, looking into its unnamed members."""
        for child in record_type.get_fields():
            if child.spelling == name:
                return child
            inner = child.type.get_canonical()
            if inner.kind == self.TK.RECORD and self._is_anonymous_record(inner.get_declaration()):
                found = self._member(inner, name)
                if found is not None:
                    return found
        return None

    def _map_error(self, entry: dict[str, Any], message: str) -> KsygenError:
        return fail(
            "data-file", f"type map: {message}", file=str(entry["label"]), line=int(entry["line"])
        )

    def _template_name(self, decl: Cursor) -> str | None:
        template = self._specialized_template(decl)
        if template is None or template.kind.is_invalid():
            return None
        return self._qualified(template)

    # -- enums -------------------------------------------------------------------------

    def _enum(self, canonical: CType, use: Cursor) -> str:
        decl = canonical.get_declaration()
        unnamed = _is_unnamed(canonical.spelling)
        enum_id = canonical.spelling if not unnamed else f"{canonical.spelling}"
        if enum_id in self.enums:
            return enum_id
        underlying = self._scalar(decl.enum_type.get_canonical())
        if not isinstance(underlying, IntTy | CharTy):
            raise fail(
                "internal",
                f"enum {canonical.spelling} has an unexpected underlying type",
                **self._where(decl),
            )
        values: list[tuple[str, int]] = []
        for child in decl.get_children():
            if child.kind == self.CK.ENUM_CONSTANT_DECL:
                values.append((child.spelling, int(child.enum_value)))
                if len(values) > self.limits.enumerators:
                    raise self._limit(
                        f"{self._display(canonical)} has more than "
                        f"{self.limits.enumerators} enumerators",
                        decl,
                    )
        base_name = use.spelling if unnamed else _base_name(canonical)
        enum = EnumDef(
            id=enum_id,
            name=self._display(canonical) if not unnamed else base_name,
            base_name=base_name,
            underlying=IntTy(underlying.bytes, underlying.signed),
            values=values,
            flags=is_flag_values(values),
            source=self._loc(decl),
        )
        self.enums[enum_id] = enum
        return enum_id

    # -- names and places --------------------------------------------------------------

    def _alias_name(self, written: CType) -> str | None:
        """The first typedef in the written type that is not from a system header."""
        ty = written
        for _ in range(64):
            kind = ty.kind
            if kind == self.TK.ELABORATED:
                ty = ty.get_named_type()
                continue
            if kind == self.TK.TYPEDEF:
                decl = ty.get_declaration()
                if not decl.location.is_in_system_header and not decl.spelling.startswith(
                    "__ksygen_"
                ):
                    return str(decl.spelling)
                ty = decl.underlying_typedef_type
                continue
            return None
        return None

    def _qualified(self, decl: Cursor) -> str:
        parts: list[str] = []
        cursor = decl
        for _ in range(256):
            if cursor is None or cursor.kind == self.CK.TRANSLATION_UNIT:
                break
            if (
                cursor.kind in self._scope_kinds
                and cursor.spelling
                and not _is_unnamed(cursor.spelling)
            ):
                parts.append(cursor.spelling)
            cursor = cursor.semantic_parent
        return "::".join(reversed(parts))

    def _display(self, canonical: CType) -> str:
        return _TAG_KEYWORDS.sub("", canonical.spelling)

    def _loc(self, cursor: Cursor) -> SourceLoc | None:
        location = cursor.location
        if location.file is None:
            return None
        return SourceLoc(self.file_label(location.file.name), location.line, location.column)

    def _where(self, cursor: Cursor | None) -> dict[str, str | int | None]:
        if cursor is None:
            return {}
        loc = self._loc(cursor)
        if loc is None:
            return {}
        return {"file": loc.file, "line": loc.line, "column": loc.column}

    def _limit(self, message: str, cursor: Cursor | None) -> KsygenError:
        return fail("limit", message, **self._where(cursor))

    def file_label(self, path: str) -> str:
        cached = self._label_cache.get(path)
        if cached is None:
            cached = self._compute_label(path)
            self._label_cache[path] = cached
        return cached

    def _compute_label(self, path: str) -> str:
        return file_label(path, self.paths, self._warn_path)

    def _warn_path(self, path: str, label: str) -> None:
        if path not in self._path_warned:
            self._path_warned.add(path)
            self.diagnostics.append(
                Diagnostic.of(
                    "path",
                    f"{label} is not under the source root; only its file name is written",
                )
            )


def file_label(path: str, paths: PathMap, warn: Any = None) -> str:
    """The label of a file in output: relative to the source root with ``/`` separators."""
    norm = os.path.normpath(path)
    for virtual, label in paths.virtual.items():
        if os.path.normcase(os.path.normpath(virtual)) == os.path.normcase(norm):
            return label
    if paths.builtin_dir is not None:
        builtin = os.path.normcase(os.path.normpath(paths.builtin_dir))
        if os.path.normcase(norm).startswith(builtin + os.sep):
            return "<ksygen>/" + norm[len(builtin) + 1 :].replace("\\", "/")
    try:
        relative = os.path.relpath(norm, paths.source_root)
    except ValueError:
        label = ntpath.basename(norm)
        if warn is not None:
            warn(path, label)
        return label
    return relative.replace("\\", "/")


# Standard library templates that the built-in headers define for real and ksygen lays out.
_LAID_OUT_STD = frozenset({"std::array", "std::pair", "std::optional"})


def _is_unnamed(spelling: str) -> bool:
    return any(marker in spelling for marker in _UNNAMED)


def _base_name(canonical: CType) -> str:
    spelling = _TAG_KEYWORDS.sub("", canonical.spelling)
    head, sep, tail = spelling.partition("<")
    return head.rsplit("::", 1)[-1] + sep + tail


def _normalize_spelling(spelling: str) -> str:
    return re.sub(r"\s+", "", _TAG_KEYWORDS.sub("", spelling))


def _array_element(written: CType, TK: Any) -> CType:
    """The element type of an array type as written, looking through sugar."""
    ty = written
    for _ in range(64):
        if ty.kind in (TK.CONSTANTARRAY, TK.INCOMPLETEARRAY):
            return ty.element_type
        if ty.kind == TK.ELABORATED:
            ty = ty.get_named_type()
        elif ty.kind == TK.TYPEDEF:
            ty = ty.get_declaration().underlying_typedef_type
        else:
            break
    return written.get_canonical().element_type
