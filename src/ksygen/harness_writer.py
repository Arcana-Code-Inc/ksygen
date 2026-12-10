"""Model -> a C++ (or C) source of ``static_assert`` checks: every record's size and alignment
and every member's offset, as ksygen computed them. Compiling the source checks the layout
against a compiler; it is never run."""

from __future__ import annotations

import json
import struct
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from ksygen.diagnostics import KsygenError, fail
from ksygen.limits import DEFAULT_LIMITS, Limits
from ksygen.model import BoolTy, CharTy, EnumRef, Field, FloatTy, IntTy, Module, Record, RecordRef

BUILTIN_PREFIX = "<ksygen>/"

_ELEMENT_HELPER = """\
template <class T> struct ksygen_element { using type = T; };
template <class T, decltype(sizeof(0)) N> struct ksygen_element<T[N]> {
  using type = typename ksygen_element<T>::type;
};
"""


@dataclass(frozen=True, slots=True)
class Source:
    """What the checks need besides the Model: how to reach the headers."""

    includes: Sequence[str]
    defines: Sequence[str] = ()
    undefines: Sequence[str] = ()
    c: bool = False
    prelude: Sequence[str] = ()  # lines before the includes: the type-map stubs


def write(module: Module, header: Sequence[str], source: Source) -> str:
    lines = [f"// {line}" for line in header]
    lines.append("")
    for define in source.defines:
        name, _, value = define.partition("=")
        lines.append(f"#define {name} {value if '=' in define else '1'}")
    for name in source.undefines:
        lines.append(f"#undef {name}")
    lines.extend(source.prelude)
    lines.append("#include <stddef.h>" if source.c else "#include <cstddef>")
    lines.extend(f'#include "{path}"' for path in source.includes)
    lines.append("")
    writer = _Writer(module, source.c)
    body = writer.records()
    if writer.needs_element_helper:
        lines.extend(_ELEMENT_HELPER.splitlines())
        lines.append("")
    lines.extend(body)
    return "\n".join(lines).rstrip("\n") + "\n"


class _Writer:
    def __init__(self, module: Module, c: bool) -> None:
        self.module = module
        self.c = c
        self.needs_element_helper = False
        self._aliases: dict[str, str] = {}
        self._names: dict[str, str | None] = {}
        self._parents: dict[str, tuple[str, Field]] = {}
        for record in module.records.values():
            for fld in record.fields:
                if isinstance(fld.ty, RecordRef):
                    target = module.records.get(fld.ty.id)
                    if target is not None and target.anon_parent == record.id:
                        self._parents.setdefault(target.id, (record.id, fld))

    def records(self) -> list[str]:
        out: list[str] = []
        for record in self.module.records.values():
            name = self.type_name(record)
            if name is None:
                continue
            out.extend(self._record(record, name))
        return out

    def _record(self, record: Record, name: str) -> list[str]:
        where = f", {record.source.file}:{record.source.line}" if record.source else ""
        lines = [f"// {record.name}{where}"]
        if name.startswith("ksygen_t"):
            lines.append(self.alias_line(record, name))
        label = _quote(record.name)
        assert_ = "_Static_assert" if self.c else "static_assert"
        alignof = "_Alignof" if self.c else "alignof"
        lines.append(f'{assert_}(sizeof({name}) == {record.size}, "{label}: size");')
        lines.append(f'{assert_}({alignof}({name}) == {record.align}, "{label}: alignment");')
        builtin = record.source is not None and record.source.file.startswith(BUILTIN_PREFIX)
        if record.kind != "opaque" and not builtin:
            for member, offset in self._members(record, record.fields, 0):
                lines.append(
                    f"{assert_}(offsetof({name}, {member}) == {offset}, "
                    f'"{label}::{_quote(member)}");'
                )
        lines.append("")
        return lines

    def _members(
        self, record: Record, fields: Sequence[Field], base_bits: int
    ) -> Iterator[tuple[str, int]]:
        for fld in fields:
            offset_bits = base_bits + fld.offset_bits
            if fld.member is not None:
                if not fld.bitfield:
                    yield fld.member, offset_bits // 8
                continue
            inner = self._unnamed_member(record, fld)
            if inner is not None:
                yield from self._members(inner, inner.fields, offset_bits)

    def _unnamed_member(self, record: Record, fld: Field) -> Record | None:
        """The record of an unnamed member (its members are named from the parent)."""
        if not isinstance(fld.ty, RecordRef) or not fld.name.startswith("anon_"):
            return None
        inner = self.module.records.get(fld.ty.id)
        if inner is None or inner.anon_parent != record.id or inner.anon_member != fld.name:
            return None
        return inner

    def type_name(self, record: Record) -> str | None:
        """A type expression for the record, or None when it cannot be named. A name with a
        comma gets an alias, because offsetof is a macro."""
        if record.base_name is not None and "," not in record.id:
            return record.id
        if record.id in self._names:
            return self._names[record.id]
        name: str | None = None
        if record.base_name is not None:
            name = f"ksygen_t{len(self._aliases)}"
            self._aliases[record.id] = record.id
        elif not self.c and record.id in self._parents:
            parent_id, fld = self._parents[record.id]
            parent_name = self.type_name(self.module.records[parent_id])
            if fld.member is not None and parent_name is not None:
                name = f"ksygen_t{len(self._aliases)}"
                self._aliases[record.id] = f"{parent_name}::{fld.member}"
        self._names[record.id] = name
        return name

    def alias_line(self, record: Record, alias: str) -> str:
        if record.base_name is not None:
            return f"using {alias} = {self._aliases[record.id]};"
        self.needs_element_helper = True
        return f"using {alias} = ksygen_element<decltype({self._aliases[record.id]})>::type;"


def _quote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------------------
# Bit samples

SAMPLE_ELEMENTS = 8
"""Array elements given a value in a sample (the others stay zero)."""

_SAMPLE_HELPER = """\
template <class T> struct ksygen_plain { using type = T; };
template <class T> struct ksygen_plain<T &> { using type = T; };
#define KSYGEN_SET(lhs, v) ((lhs) = static_cast<typename ksygen_plain<decltype(lhs)>::type>(v))
"""


@dataclass(frozen=True, slots=True)
class _Leaf:
    path: str
    offset_bits: int
    size_bits: int
    value: int | float
    float_bytes: int = 0  # 4 or 8 for a floating-point leaf


def write_samples(
    module: Module, header: Sequence[str], source: Source, limits: Limits = DEFAULT_LIMITS
) -> tuple[str, str]:
    """The bit-sample source and the JSON with the bytes ksygen expects for each sample.

    Each sample is a global object whose fields hold distinct values: in C++ a ``constinit``
    object built by a ``constexpr`` function that assigns every member that can be named; in C
    an object with designated initializers. Members that cannot be named (private, unnamed,
    pointers, bytes) stay zero, and a union gets a value in its first member only. The expected
    bytes assume a little-endian target.

    A sample repeats the members of every record it contains, so the work grows with the
    nesting. The object bytes and the members visited, over all samples, are limited.
    """
    lines = [f"// {line}" for line in header]
    lines.append("")
    for define in source.defines:
        name, _, value = define.partition("=")
        lines.append(f"#define {name} {value if '=' in define else '1'}")
    for name in source.undefines:
        lines.append(f"#undef {name}")
    lines.extend(source.prelude)
    lines.extend(f'#include "{path}"' for path in source.includes)
    lines.append("")
    if not source.c:
        lines.extend(_SAMPLE_HELPER.splitlines())
        lines.append("")
    samples: list[dict[str, object]] = []
    namer = _Writer(module, source.c)
    total_bytes = 0
    visited = 0
    for record in module.records.values():
        if not _samplable(module, record):
            continue
        type_name = namer.type_name(record)
        if type_name is None:
            continue
        total_bytes += record.size
        if total_bytes > limits.sample_bytes:
            raise _sample_limit(
                f"the bit samples would hold more than {limits.sample_bytes} bytes "
                f"({record.name} is {record.size} bytes)",
                record,
            )
        index = len(samples)
        symbol = f"ksygen_sample_{index}"
        counter = _Counter(record, visited, limits.sample_members)
        leaves = list(_leaves(module, record, "", 0, counter))
        visited = counter.visited
        if type_name.startswith("ksygen_t"):
            lines.append(namer.alias_line(record, type_name))
        lines.extend(_sample_lines(type_name, symbol, index, leaves, source.c))
        lines.append("")
        samples.append(
            {
                "symbol": symbol,
                "type": record.name,
                "size": record.size,
                "bytes": _expected(record.size, leaves).hex(),
                "values": [{"path": leaf.path, "value": leaf.value} for leaf in leaves],
            }
        )
    document = {
        "format": "ksygen-bit-samples/1",
        "target": module.target,
        "endian": "le",
        "samples": samples,
    }
    text = "\n".join(lines).rstrip("\n") + "\n"
    return text, json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _samplable(module: Module, record: Record) -> bool:
    """A named struct or union without a vptr, a reference, a pointer it cannot name, or a
    flexible array member (a sample is value-initialized, which a reference member does not
    allow, and C++ has no flexible array members)."""
    if record.kind == "opaque" or record.base_name is None:
        return False
    return not _has_blocker(module, record, set())


def _has_blocker(module: Module, record: Record, seen: set[str]) -> bool:
    if record.id in seen:
        return False
    seen.add(record.id)
    for fld in record.fields:
        if fld.role == "vptr" or fld.flexible:
            return True
        if fld.role == "pointer" and fld.member is None and not fld.dims:
            return True
        if isinstance(fld.ty, RecordRef):
            inner = module.records.get(fld.ty.id)
            if inner is not None and _has_blocker(module, inner, seen):
                return True
    return False


class _Counter:
    """Numbers the values of one sample and counts the members visited, over all samples."""

    def __init__(self, record: Record, visited: int, limit: int) -> None:
        self.n = 0
        self.record = record
        self.visited = visited
        self.limit = limit

    def next(self) -> int:
        self.n += 1
        return self.n

    def visit(self) -> None:
        self.visited += 1
        if self.visited > self.limit:
            raise _sample_limit(
                f"the bit samples would visit more than {self.limit} members "
                f"(while sampling {self.record.name})",
                self.record,
            )


def _sample_limit(message: str, record: Record) -> KsygenError:
    if record.source is None:
        return fail("limit", message)
    return fail("limit", message, file=record.source.file, line=record.source.line)


def _leaves(
    module: Module, record: Record, prefix: str, base_bits: int, counter: _Counter
) -> Iterator[_Leaf]:
    fields = record.fields
    if record.kind == "union":
        fields = [f for f in fields if f.member is not None or _unnamed(module, record, f)][:1]
    for fld in fields:
        counter.visit()
        if fld.member is None:
            inner = _unnamed(module, record, fld)
            if inner is not None:
                yield from _leaves(module, inner, prefix, base_bits + fld.offset_bits, counter)
            continue
        if fld.flexible:
            continue
        name = prefix + fld.member
        count = fld.count
        element_bits = fld.size_bits // count if count else 0
        for flat in range(min(count, SAMPLE_ELEMENTS)):
            if flat:
                counter.visit()
            path = name + _subscript(fld.dims, flat) if fld.dims else name
            offset = base_bits + fld.offset_bits + flat * element_bits
            size = fld.size_bits if fld.bitfield else element_bits
            yield from _element_leaves(module, fld, path, offset, size, counter=counter)


def _element_leaves(
    module: Module, fld: Field, path: str, offset: int, size: int, *, counter: _Counter
) -> Iterator[_Leaf]:
    ty = fld.ty
    if isinstance(ty, RecordRef):
        inner = module.records.get(ty.id)
        if inner is not None and inner.kind != "opaque":
            yield from _leaves(module, inner, path + ".", offset, counter)
        return
    k = counter.next()
    if isinstance(ty, BoolTy):
        yield _Leaf(path, offset, size, 1)
    elif isinstance(ty, CharTy):
        yield _Leaf(path, offset, size, 0x41 + k % 26)
    elif isinstance(ty, IntTy):
        yield _Leaf(path, offset, size, _int_value(k, size, ty.signed))
    elif isinstance(ty, EnumRef):
        enum = module.enums[ty.id]
        fitting = [v for _, v in enum.values if _fits(v, size, enum.underlying.signed)]
        yield _Leaf(path, offset, size, fitting[k % len(fitting)] if fitting else 0)
    elif isinstance(ty, FloatTy):
        yield _Leaf(path, offset, size, k + 0.5, float_bytes=ty.bytes)


def _unnamed(module: Module, record: Record, fld: Field) -> Record | None:
    if not isinstance(fld.ty, RecordRef) or not fld.name.startswith("anon_"):
        return None
    inner = module.records.get(fld.ty.id)
    if inner is None or inner.anon_parent != record.id or inner.anon_member != fld.name:
        return None
    return inner


def _subscript(dims: tuple[int, ...], flat: int) -> str:
    indices = []
    for dim in reversed(dims):
        indices.append(flat % dim)
        flat //= dim
    return "".join(f"[{i}]" for i in reversed(indices))


def _int_value(k: int, bits: int, signed: bool) -> int:
    mask = (1 << bits) - 1
    raw = ((k * 0x9E3779B97F4A7C15) >> 11) & mask or 1
    if signed and raw >> (bits - 1):
        return raw - (1 << bits)
    return raw


def _fits(value: int, bits: int, signed: bool) -> bool:
    if signed:
        return -(1 << (bits - 1)) <= value < (1 << (bits - 1))
    return 0 <= value < (1 << bits)


def _expected(size: int, leaves: Sequence[_Leaf]) -> bytes:
    image = bytearray(size)
    for leaf in leaves:
        if leaf.float_bytes:
            data = struct.pack("<f" if leaf.float_bytes == 4 else "<d", leaf.value)
            start = leaf.offset_bits // 8
            image[start : start + len(data)] = data
            continue
        assert isinstance(leaf.value, int)
        raw = leaf.value & ((1 << leaf.size_bits) - 1)
        for i in range(leaf.size_bits):
            if raw >> i & 1:
                bit = leaf.offset_bits + i
                image[bit // 8] |= 1 << (bit % 8)
    return bytes(image)


def _literal(value: int | float) -> str:
    if isinstance(value, float):
        return repr(value)
    if value == -(1 << 63):
        return "(-9223372036854775807LL - 1)"
    if value < 0:
        return f"({value}LL)"
    return f"{value}ULL"


def _sample_lines(
    type_name: str, symbol: str, index: int, leaves: Sequence[_Leaf], c: bool
) -> list[str]:
    if c:
        lines = [f"{type_name} {symbol} = {{"]
        lines.extend(f"  .{leaf.path} = {_literal(leaf.value)}," for leaf in leaves)
        lines.append("};")
        return lines
    lines = [f"constexpr {type_name} ksygen_make_{index}() {{", f"  {type_name} s{{}};"]
    lines.extend(f"  KSYGEN_SET(s.{leaf.path}, {_literal(leaf.value)});" for leaf in leaves)
    lines += [
        "  return s;",
        "}",
        f'extern "C" constinit {type_name} {symbol} = ksygen_make_{index}();',
    ]
    return lines
