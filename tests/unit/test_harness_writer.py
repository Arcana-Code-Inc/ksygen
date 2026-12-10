from __future__ import annotations

import json
import struct

import pytest

from ksygen.diagnostics import KsygenError
from ksygen.harness_writer import Source, write, write_samples
from ksygen.limits import Limits
from ksygen.model import (
    BoolTy,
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
)

U1, U2, U4, S4 = IntTy(1, False), IntTy(2, False), IntTy(4, False), IntTy(4, True)


def rec(rid: str, size: int, align: int, fields: list[Field], **kw: object) -> Record:
    kw.setdefault("base_name", rid)
    return Record(id=rid, name=rid, kind="struct", size=size, align=align, fields=fields, **kw)  # type: ignore[arg-type]


def fld(name: str, offset_bits: int, size_bits: int, ty: object, **kw: object) -> Field:
    kw.setdefault("member", name)
    return Field(name, offset_bits, size_bits, ty, **kw)  # type: ignore[arg-type]


def module(*records: Record, enums: dict[str, EnumDef] | None = None) -> Module:
    return Module(
        target="msvc-x64",
        triple="x86_64-pc-windows-msvc",
        root=records[0].id,
        records={r.id: r for r in records},
        enums=enums or {},
    )


SRC = Source(includes=["save.h"], defines=["A=1", "B"], undefines=["C"])


def test_static_asserts() -> None:
    root = rec(
        "game::Save",
        12,
        4,
        [
            fld("a", 0, 8, U1),
            fld("bits", 8, 3, U1, bitfield=True),
            fld("hidden", 16, 16, U2, member=None),
            fld("b", 32, 32, U4),
            fld("c", 64, 32, S4),
        ],
        source=SourceLoc("save.h", 3, 8),
    )
    text = write(module(root), ["Header"], SRC)
    assert text.startswith("// Header\n\n#define A 1\n#define B 1\n#undef C\n#include <cstddef>\n")
    assert '#include "save.h"\n' in text
    assert 'static_assert(sizeof(game::Save) == 12, "game::Save: size");' in text
    assert 'static_assert(alignof(game::Save) == 4, "game::Save: alignment");' in text
    assert 'static_assert(offsetof(game::Save, b) == 4, "game::Save::b");' in text
    assert "bits" not in text.split("// game::Save")[1]  # no offsetof for a bit-field
    assert "hidden" not in text
    assert text.endswith("\n") and not text.endswith("\n\n")


def test_comma_names_get_an_alias_and_unnamed_members_are_reached() -> None:
    pair = rec("std::pair<int, float>", 8, 4, [fld("first", 0, 32, S4), fld("second", 32, 32, U4)])
    anon = Record(
        id="S::(anonymous anon_union)",
        name="S::anon_union",
        kind="union",
        size=4,
        align=4,
        fields=[fld("i", 0, 32, S4), fld("f", 0, 32, FloatTy(4))],
        anon_parent="S",
        anon_member="anon_union",
    )
    named = Record(
        id="S::(anonymous color)",
        name="S::color",
        kind="struct",
        size=2,
        align=1,
        fields=[fld("r", 0, 8, U1), fld("g", 8, 8, U1)],
        anon_parent="S",
        anon_member="color",
    )
    root = rec(
        "S",
        20,
        4,
        [
            fld("p", 0, 64, RecordRef(pair.id)),
            fld("anon_union", 64, 32, RecordRef(anon.id), member=None),
            fld("color", 96, 32, RecordRef(named.id), dims=(2,)),
        ],
    )
    text = write(module(root, pair, anon, named), [], SRC)
    assert "using ksygen_t0 = std::pair<int, float>;" in text
    assert "offsetof(ksygen_t0, second) == 4" in text
    assert "offsetof(S, i) == 8" in text and "offsetof(S, f) == 8" in text
    assert "using ksygen_t1 = ksygen_element<decltype(S::color)>::type;" in text
    assert "template <class T> struct ksygen_element" in text
    assert "offsetof(ksygen_t1, g) == 1" in text
    assert "(anonymous anon_union)" not in text  # the unnamed union itself has no name


def test_c_and_opaque_and_builtin_records() -> None:
    opaque = Record(id="struct O", name="O", kind="opaque", size=8, align=8, base_name="O")
    builtin = rec(
        "struct B", 4, 4, [fld("x", 0, 32, S4)], source=SourceLoc("<ksygen>/stdint.h", 1, 1)
    )
    root = rec("struct R", 12, 4, [fld("o", 0, 64, RecordRef(opaque.id)), fld("y", 64, 32, S4)])
    text = write(module(root, opaque, builtin), [], Source(includes=["r.h"], c=True))
    assert "#include <stddef.h>" in text
    assert '_Static_assert(_Alignof(struct R) == 4, "struct R: alignment");' in text
    assert "offsetof(struct R, y) == 8" in text
    assert "sizeof(struct O) == 8" in text and "offsetof(struct O" not in text
    assert "sizeof(struct B) == 4" in text and "offsetof(struct B" not in text


def test_samples_bytes_for_bitfields_and_scalars() -> None:
    root = rec(
        "S",
        16,
        8,
        [
            fld("a", 0, 3, U1, bitfield=True),
            fld("s", 3, 4, S4, bitfield=True),
            fld("flag", 8, 8, BoolTy(1)),
            fld("h", 16, 16, U2),
            fld("f", 32, 32, FloatTy(4)),
            fld("d", 64, 64, FloatTy(8)),
        ],
    )
    source, expected = write_samples(module(root), ["H"], SRC)
    doc = json.loads(expected)
    assert doc["format"] == "ksygen-bit-samples/1" and doc["endian"] == "le"
    (sample,) = doc["samples"]
    values = {v["path"]: v["value"] for v in sample["values"]}
    image = bytes.fromhex(sample["bytes"])
    assert len(image) == 16
    assert image[0] & 0b111 == values["a"]
    raw = (image[0] >> 3) & 0b1111
    assert (raw - 16 if raw >= 8 else raw) == values["s"]
    assert image[1] == 1 and values["flag"] == 1
    assert struct.unpack_from("<H", image, 2)[0] == values["h"]
    assert struct.unpack_from("<f", image, 4)[0] == values["f"]
    assert struct.unpack_from("<d", image, 8)[0] == values["d"]
    assert "constexpr S ksygen_make_0() {" in source
    assert "KSYGEN_SET(s.a, " in source
    assert 'extern "C" constinit S ksygen_sample_0 = ksygen_make_0();' in source


def test_samples_arrays_unions_enums_and_exclusions() -> None:
    enum = EnumDef(
        id="E", name="E", base_name="E", underlying=U1, values=[("A", 0), ("B", 2)], flags=False
    )
    union = Record(
        id="U",
        name="U",
        kind="union",
        size=4,
        align=4,
        base_name="U",
        fields=[fld("x", 0, 16, U2), fld("y", 0, 32, U4)],
    )
    root = rec(
        "R",
        40,
        4,
        [
            fld("arr", 0, 8 * 12, U1, dims=(3, 4)),
            fld("u", 96, 32, RecordRef("U")),
            fld("e", 128, 8, EnumRef("E")),
            fld("p", 192, 64, PointerTy(8), role="pointer"),
        ],
    )
    vtable = rec("V", 16, 8, [fld("vptr", 0, 64, PointerTy(8), role="vptr", member=None)])
    reference = rec("Ref", 8, 8, [fld("r", 0, 64, PointerTy(8), role="pointer", member=None)])
    flexible = rec("F", 4, 4, [fld("n", 0, 32, U4), fld("data", 32, 0, U1, flexible=True)])
    source, expected = write_samples(
        module(root, union, vtable, reference, flexible, enums={"E": enum}), [], SRC
    )
    doc = json.loads(expected)
    assert [s["type"] for s in doc["samples"]] == ["R", "U"]
    values = {v["path"]: v["value"] for v in doc["samples"][0]["values"]}
    assert list(values)[:8] == [f"arr[{i // 4}][{i % 4}]" for i in range(8)]
    assert "arr[2][0]" not in values  # only the first elements get a value
    assert "u.x" in values and "u.y" not in values  # a union's first member
    assert values["e"] in (0, 2)
    assert "p" not in values
    image = bytes.fromhex(doc["samples"][0]["bytes"])
    assert image[8:12] == bytes(4)
    assert struct.unpack_from("<H", image, 12)[0] == values["u.x"]
    assert "ksygen_make_2" not in source


def test_c_samples_use_designated_initializers() -> None:
    root = rec("struct P", 8, 4, [fld("x", 0, 32, S4), fld("y", 32, 32, S4)])
    source, _ = write_samples(module(root), [], Source(includes=["p.h"], c=True))
    assert "struct P ksygen_sample_0 = {\n  .x = " in source
    assert "constexpr" not in source and "KSYGEN_SET" not in source


def test_signed_literals() -> None:
    from ksygen.harness_writer import _literal

    assert _literal(-(1 << 63)) == "(-9223372036854775807LL - 1)"
    assert _literal(-5) == "(-5LL)"
    assert _literal(7) == "7ULL"
    assert _literal(1.5) == "1.5"


def test_sample_limits() -> None:
    inner = rec("I", 4, 4, [fld("a", 0, 32, U4)])
    array = fld("i", 0, 256, RecordRef("I"), dims=(8,))
    outer = rec("O", 32, 4, [array], source=SourceLoc("o.h", 3, 8))
    mod = module(outer, inner)
    # O visits its array field, 7 more elements, and the member of each element (16); I visits 1.
    write_samples(mod, [], SRC, Limits(sample_members=17))
    with pytest.raises(KsygenError) as info:
        write_samples(mod, [], SRC, Limits(sample_members=15))
    diagnostic = info.value.diagnostics[0]
    assert diagnostic.code == "limit" and "15 members (while sampling O)" in diagnostic.message
    assert (diagnostic.file, diagnostic.line) == ("o.h", 3)
    write_samples(mod, [], SRC, Limits(sample_bytes=36))
    with pytest.raises(KsygenError) as info:
        write_samples(mod, [], SRC, Limits(sample_bytes=35))
    assert "35 bytes (I is 4 bytes)" in info.value.diagnostics[0].message
