from __future__ import annotations

import pytest

from ksygen.diagnostics import KsygenError
from ksygen.ksy_writer import write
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
    RecordRef,
    SourceLoc,
    Todo,
)
from ksygen.plan import Plan, PlanItem, PlanOptions, build

U1 = IntTy(1, False)
U2 = IntTy(2, False)
U4 = IntTy(4, False)
U8 = IntTy(8, False)
S4 = IntTy(4, True)


def loc(line: int) -> SourceLoc:
    return SourceLoc("t.h", line, 5)


def field(name: str, offset: int, ty: object, size: int | None = None, **kw: object) -> Field:
    width = size if size is not None else _bits(ty)
    return Field(name=name, offset_bits=offset, size_bits=width, ty=ty, **kw)  # type: ignore[arg-type]


def _bits(ty: object) -> int:
    for attr in ("bytes", "size"):
        if hasattr(ty, attr):
            return int(getattr(ty, attr)) * 8
    raise AssertionError(ty)


def module(*records: Record, enums: tuple[EnumDef, ...] = ()) -> Module:
    return Module(
        target="t",
        triple="x",
        root=records[0].id,
        records={r.id: r for r in records},
        enums={e.id: e for e in enums},
    )


def struct(rid: str, size: int, fields: list[Field], align: int = 4, **kw: object) -> Record:
    return Record(
        id=rid,
        name=rid,
        kind="struct",
        size=size,
        align=align,
        fields=fields,
        base_name=rid,
        source=loc(1),
        **kw,  # type: ignore[arg-type]
    )


def ids(items: list[PlanItem]) -> list[str]:
    return [i.id for i in items]


def plan_of(*records: Record, **kw: object) -> Plan:
    return build(module(*records), PlanOptions(**kw))  # type: ignore[arg-type]


def test_whole_byte_padding_between_and_after_fields() -> None:
    rec = struct("S", 16, [field("a", 0, IntTy(1, False)), field("b", 32, U4), field("c", 64, U2)])
    plan = plan_of(rec)
    assert ids(plan.root.seq) == ["a", "pad_after_a", "b", "c", "pad_end"]
    assert plan.root.seq[1].size == 3
    assert plan.root.seq[4].size == 6
    assert plan.root.seq[1].doc is None and plan.root.seq[1].role is None


def test_padding_before_the_first_field() -> None:
    plan = plan_of(struct("S", 8, [field("a", 32, U4)]))
    assert ids(plan.root.seq) == ["pad_before_a", "a"]


@pytest.mark.parametrize("start", range(8))
def test_gaps_at_every_bit_position(start: int) -> None:
    """A 3-bit field at ``start`` and a byte field after it: every bit is read once."""
    rec = struct("S", 4, [field("x", start, U4, size=3, bitfield=True), field("y", 16, U1)])
    plan = plan_of(rec)
    total = 0
    for item in plan.root.seq:
        if isinstance(item.type, str) and item.type.startswith("b"):
            total += int(item.type[1:-2])
        elif item.type == "u1":
            total += 8
        else:
            assert item.size is not None
            total += item.size * 8
    assert total == 32
    if start > 0:
        assert plan.root.seq[0].id == "pad_bits_before_x"
        assert plan.root.seq[0].type == f"b{start}le"


def test_msvc_and_itanium_bitfield_layouts() -> None:
    # struct F { uint8_t a : 4; uint32_t b : 4; uint8_t c; };
    msvc = struct(
        "F",
        12,
        [
            field("a", 0, U1, size=4, bitfield=True),
            field("b", 32, U4, size=4, bitfield=True),
            field("c", 64, U1),
        ],
    )
    itanium = struct(
        "F",
        4,
        [
            field("a", 0, U1, size=4, bitfield=True),
            field("b", 4, U4, size=4, bitfield=True),
            field("c", 8, U1),
        ],
    )
    assert ids(plan_of(msvc).root.seq) == [
        "a",
        "pad_bits_after_a",
        "pad_after_a",
        "b",
        "pad_bits_after_b",
        "pad_after_b",
        "c",
        "pad_end",
    ]
    assert ids(plan_of(itanium).root.seq) == ["a", "b", "c", "pad_end"]


def test_bit_gap_inside_one_byte_and_into_the_next() -> None:
    rec = struct(
        "S",
        2,
        [
            field("a", 0, U2, size=2, bitfield=True),
            field("b", 5, U2, size=2, bitfield=True),
            field("c", 11, U2, size=5, bitfield=True),
        ],
    )
    seq = plan_of(rec).root.seq
    assert [(i.id, i.type) for i in seq] == [
        ("a", "b2le"),
        ("pad_bits_after_a", "b3le"),
        ("b", "b2le"),
        ("pad_bits_after_b", "b1le"),
        ("pad_bits_before_c", "b3le"),
        ("c", "b5le"),
    ]


def test_signed_bitfield_has_raw_item_and_value_instance() -> None:
    rec = struct("S", 1, [field("offset", 0, IntTy(1, True), size=5, bitfield=True, source=loc(3))])
    plan = plan_of(rec)
    raw = plan.root.seq[0]
    assert (raw.id, raw.type, raw.orig_id) == ("offset_raw", "b5le", "offset")
    instance = plan.root.instances[0]
    assert instance.id == "offset"
    assert instance.value == "offset_raw >= 16 ? offset_raw - 32 : offset_raw"
    assert ids(plan.root.seq) == ["offset_raw", "pad_bits_after_offset"]


def test_generated_names_take_part_in_collisions() -> None:
    rec = struct("S", 8, [field("a", 0, U1), field("pad_after_a", 32, U4)])
    seq = plan_of(rec).root.seq
    assert ids(seq) == ["a", "pad_after_a", "pad_after_a_2"]
    assert seq[2].orig_id == "pad_after_a"


def test_prefixes_and_orig_id() -> None:
    rec = struct("S", 8, [field("m_savedAt", 0, U8)], align=8)
    item = plan_of(rec).root.seq[0]
    assert (item.id, item.orig_id) == ("saved_at", "m_savedAt")
    item = plan_of(rec, strip_prefixes=()).root.seq[0]
    assert item.id == "m_saved_at"


def test_items_for_scalar_types() -> None:
    rec = struct(
        "S",
        24,
        [
            field("b", 0, BoolTy(1), notes=("bool",), source=loc(2)),
            field("c", 8, CharTy(1, True)),
            field("u", 16, CharTy(1, False)),
            field("f", 32, FloatTy(4)),
            field(
                "p", 64, PointerTy(8), role="pointer", todos=(Todo("pointer", "p is a pointer"),)
            ),
            field("x", 128, BytesTy(8, "unsupported-type"), todos=(Todo("unsupported-type", "x"),)),
        ],
    )
    plan = plan_of(rec)
    by_id = {i.id: i for i in plan.root.seq}
    assert by_id["b"].type == "u1" and by_id["b"].doc == "t.h:2; bool"
    assert by_id["c"].type == "s1" and by_id["u"].type == "u1"
    assert by_id["f"].type == "f4"
    assert by_id["p"].type == "u8" and by_id["p"].role == "pointer"
    assert by_id["x"].size == 8 and by_id["x"].role == "opaque"
    codes = sorted(d.code for d in plan.diagnostics)
    assert codes == ["pointer", "unsupported-type"]
    assert {d.item for d in plan.diagnostics} == {"s.p", "s.x"}


def test_arrays() -> None:
    rec = struct(
        "S",
        48,
        [
            field("raw", 0, U1, size=32, dims=(4,)),
            field("name", 32, CharTy(1, True), size=64, dims=(8,)),
            field("wide", 96, CharTy(2, False), size=64, dims=(4,)),
            field("w32", 160, CharTy(4, False), size=64, dims=(2,)),
            field("grid", 224, S4, size=128, dims=(2, 2)),
        ],
    )
    plan = plan_of(rec)
    by_id = {i.id: i for i in plan.root.seq}
    assert (by_id["raw"].type, by_id["raw"].size) == (None, 4)
    assert (by_id["name"].type, by_id["name"].size) == ("strz", 8)
    assert (by_id["wide"].type, by_id["wide"].size, by_id["wide"].encoding) == (
        "strz",
        8,
        "UTF-16LE",
    )
    assert by_id["w32"].size == 8 and by_id["w32"].todos[0].code == "wchar-utf32"
    assert (by_id["grid"].repeat, by_id["grid"].repeat_expr) == ("expr", 4)
    assert by_id["grid"].doc == "[2][2] row-major"
    assert plan.ks_version == "0.11"
    assert plan.encoding == "UTF-8"


def test_large_repeat_warns() -> None:
    rec = struct(
        "Big",
        4_000_004 * 4,
        [
            field("ok", 0, S4, size=32_000_000, dims=(1_000_000,)),
            field("big", 32_000_000, S4, size=32_000_032, dims=(1_000_001,)),
        ],
    )
    by_id = {i.id: i for i in plan_of(rec).root.seq}
    assert by_id["ok"].todos == []
    assert [t.code for t in by_id["big"].todos] == ["large-repeat"]
    assert "1000001 items" in by_id["big"].todos[0].message


def test_meta_encoding_only_when_a_string_is_present() -> None:
    plan = plan_of(struct("S", 4, [field("a", 0, U4)]))
    assert plan.encoding is None and plan.ks_version is None


def test_flexible_array_has_no_tail_padding() -> None:
    rec = struct(
        "S",
        8,
        [field("n", 0, U4), field("c", 32, U1), field("data", 40, U1, size=0, flexible=True)],
    )
    seq = plan_of(rec).root.seq
    assert ids(seq) == ["n", "c", "data"]
    assert seq[2].repeat == "eos" and seq[2].todos[0].code == "flexible-array"


def test_union_member_and_type() -> None:
    union = Record(
        id="U",
        name="U",
        kind="union",
        size=4,
        align=4,
        fields=[field("i", 0, S4), field("f", 0, FloatTy(4))],
        base_name="U",
    )
    rec = struct("S", 8, [field("u", 0, RecordRef("U"), size=32), field("n", 32, U4)])
    plan = plan_of(rec, union)
    item = plan.root.seq[0]
    assert (item.type, item.size, item.role) == ("u", 4, "union")
    assert item.todos[0].code == "union"
    union_type = plan.types[0]
    assert union_type.seq == []
    assert [(i.id, i.pos) for i in union_type.instances] == [("i", 0), ("f", 0)]


def test_opaque_records_are_bytes() -> None:
    opaque = Record(
        id="O",
        name="O",
        kind="opaque",
        size=16,
        align=8,
        base_name="O",
        opaque_reason=Todo("inheritance", "O has base classes"),
    )
    rec = struct(
        "S",
        32,
        [
            field("o", 0, RecordRef("O"), size=128),
            field("arr", 128, RecordRef("O"), size=128, dims=(1,)),
        ],
        align=8,
    )
    plan = plan_of(rec, opaque)
    assert plan.types == []
    assert plan.root.seq[0].size == 16 and plan.root.seq[0].todos[0].code == "inheritance"
    assert plan.root.seq[1].size == 16


def test_type_names_order_and_anonymous_records() -> None:
    inner = Record(
        id="S::(anonymous color)",
        name="S::color",
        kind="struct",
        size=4,
        align=1,
        fields=[field("r", 0, U1)],
        anon_parent="S",
        anon_member="color",
    )
    other = struct("ns::S", 4, [field("x", 0, U4)])
    other.base_name = "S"
    rec = struct(
        "S",
        8,
        [
            field("color", 0, RecordRef(inner.id), size=32),
            field("other", 32, RecordRef("ns::S"), size=32),
        ],
    )
    plan = plan_of(rec, inner, other)
    assert plan.meta_id == "s"
    assert [t.id for t in plan.types] == ["s_color", "s_2"]
    assert plan.root.seq[0].type == "s_color"
    assert plan.root.seq[1].type == "s_2"


def test_meta_id_override_reserves_the_name() -> None:
    plan = plan_of(struct("S", 4, [field("a", 0, U4)]), meta_id="custom")
    assert plan.meta_id == "custom"


def test_enums_aliases_and_items() -> None:
    enum = EnumDef(
        id="Dir",
        name="Dir",
        base_name="Dir",
        underlying=IntTy(1, True),
        values=[("North", 0), ("East", 1), ("Up", 0)],
        source=loc(9),
    )
    rec = struct("S", 1, [field("d", 0, EnumRef("Dir"), size=8)], align=1)
    plan = build(module(rec, enums=(enum,)), PlanOptions())
    item = plan.root.seq[0]
    assert (item.type, item.enum) == ("s1", "dir")
    values = plan.enums[0].values
    assert [(v.value, v.id) for v in values] == [(0, "north"), (1, "east")]
    assert values[0].todos[0].code == "enum-alias"
    assert any(d.code == "enum-alias" and d.item == "dir.north" for d in plan.diagnostics)


def test_broken_invariants_are_internal_errors() -> None:
    rec = struct("S", 4, [field("a", 0, U4), field("b", 16, U2)])
    with pytest.raises(KsygenError) as info:
        plan_of(rec)
    assert {d.code for d in info.value.diagnostics} == {"internal"}


def test_product_spec_example_items() -> None:
    kind = EnumDef(
        id="ItemKind",
        name="ItemKind",
        base_name="ItemKind",
        underlying=U1,
        values=[("None", 0), ("Weapon", 1), ("Armor", 2)],
    )
    item = struct(
        "Item",
        8,
        [
            field("id", 0, U4),
            field("kind", 32, EnumRef("ItemKind"), size=8),
            field("count", 48, U2),
        ],
    )
    slot = struct(
        "Slot",
        88,
        [
            field("name", 0, CharTy(1, True), size=128, dims=(16,)),
            field("level", 128, U1),
            field("hp", 160, FloatTy(4)),
            field("items", 192, RecordRef("Item"), size=512, dims=(8,)),
        ],
    )
    header = struct(
        "SaveHeader",
        16,
        [field("magic", 0, U4), field("version", 32, U2), field("savedAt", 64, U8)],
        align=8,
    )
    root = struct(
        "SaveData",
        288,
        [
            field("header", 0, RecordRef("SaveHeader"), size=128),
            field("slots", 128, RecordRef("Slot"), size=3 * 88 * 8, dims=(3,)),
            field("flags", 2240, U4, size=3, bitfield=True),
            field("difficulty", 2243, U4, size=2, bitfield=True),
        ],
        align=8,
    )
    plan = build(module(root, header, slot, item, enums=(kind,)), PlanOptions())
    text = write(plan, ["h"])
    assert ids(plan.root.seq) == [
        "header",
        "slots",
        "flags",
        "difficulty",
        "pad_bits_after_difficulty",
        "pad_end",
    ]
    assert plan.root.seq[-1].size == 7
    assert [t.id for t in plan.types] == ["save_header", "slot", "item"]
    assert "-orig-id: savedAt" in text
    assert "    1: weapon\n" in text
