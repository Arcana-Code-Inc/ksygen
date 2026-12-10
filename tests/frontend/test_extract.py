"""libclang extraction to the Model, for each bundled target."""

from __future__ import annotations

from pathlib import Path

import pytest

from ksygen import datafiles
from ksygen.frontends.cpp import CppOptions, parse
from ksygen.model import BytesTy, CharTy, FloatTy, IntTy, Module, PointerTy, Record, RecordRef
from tests.conftest import FIXTURES, TARGETS


def extract(header: Path, root: str, target: str, **kw: object) -> Module:
    options = CppOptions(
        headers=[header.name],
        target=datafiles.load_target(target),
        root=root,
        cwd=header.parent,
        source_root=header.parent,
        **kw,  # type: ignore[arg-type]
    )
    return parse(options).module


def fields(module: Module, record: str) -> dict[str, tuple[int, int]]:
    return {f.name: (f.offset_bits, f.size_bits) for f in module.records[record].fields}


# The table in docs/targets.md.
LONG = {"msvc-x64": 4, "x64-sysv": 8, "arm64-apple": 8, "arm64-aapcs": 8}
WCHAR = {"msvc-x64": 2, "x64-sysv": 4, "arm64-apple": 4, "arm64-aapcs": 4}
LONG_DOUBLE = {"msvc-x64": 8, "x64-sysv": 16, "arm64-apple": 8, "arm64-aapcs": 16}
CHAR_SIGNED = {"msvc-x64": True, "x64-sysv": True, "arm64-apple": True, "arm64-aapcs": False}


@pytest.mark.parametrize("target", TARGETS)
def test_targets_table(target: str) -> None:
    module = extract(FIXTURES / "basic-types" / "types.h", "BasicTypes", target)
    by_name = {f.name: f for f in module.records["BasicTypes"].fields}
    assert by_name["l"].ty == IntTy(LONG[target], True)
    assert by_name["wc"].size_bits == WCHAR[target] * 8
    assert isinstance(by_name["wc"].ty, CharTy)
    assert by_name["c"].ty == CharTy(1, CHAR_SIGNED[target])
    ld = by_name["ld"].ty
    if LONG_DOUBLE[target] == 8:
        assert ld == FloatTy(8)
    else:
        assert ld == BytesTy(16, "long-double")
        assert by_name["ld"].todos[0].code == "long-double"
    assert by_name["size"].ty == IntTy(8, False)
    assert by_name["item"].notes == ("typedef ItemId",)
    assert by_name["b"].notes == ("bool",)


@pytest.mark.parametrize("target", TARGETS)
def test_spec_example_layout(target: str) -> None:
    module = extract(FIXTURES / "spec-example" / "save.h", "SaveData", target)
    root = module.records["SaveData"]
    assert root.size == 288
    assert fields(module, "SaveData") == {
        "header": (0, 128),
        "slots": (128, 3 * 88 * 8),
        "flags": (2240, 3),
        "difficulty": (2243, 2),
    }
    assert list(module.records) == ["SaveData", "SaveHeader", "Slot", "Item"]
    assert module.records["Slot"].size == 88
    assert list(module.enums) == ["ItemKind"]
    assert module.enums["ItemKind"].values == [("None", 0), ("Weapon", 1), ("Armor", 2)]
    assert root.source is not None and (root.source.file, root.source.line) == ("save.h", 7)


@pytest.mark.parametrize(
    ("target", "size", "b_offset", "c_offset"),
    [
        ("msvc-x64", 12, 32, 64),
        ("x64-sysv", 4, 4, 8),
        ("arm64-apple", 4, 4, 8),
        ("arm64-aapcs", 4, 4, 8),
    ],
)
def test_bitfield_rules_differ(target: str, size: int, b_offset: int, c_offset: int) -> None:
    module = extract(FIXTURES / "bitfield-mixed-types" / "bitfields.h", "F", target)
    assert module.records["F"].size == size
    assert fields(module, "F") == {"a": (0, 4), "b": (b_offset, 4), "c": (c_offset, 8)}


def test_unnamed_bitfields_are_gaps() -> None:
    module = extract(FIXTURES / "bitfield-mixed-types" / "bitfields.h", "Flags", "x64-sysv")
    names = [f.name for f in module.records["Flags"].fields]
    assert names == ["visible", "locked", "layer", "offset", "mode", "dirty", "counter", "tail"]
    offset = next(f for f in module.records["Flags"].fields if f.name == "offset")
    assert offset.bitfield and offset.ty == IntTy(2, True)


def test_nested_and_anonymous_records() -> None:
    module = extract(FIXTURES / "nested-records" / "nested.h", "game::Actor", "msvc-x64")
    actor = module.records["game::Actor"]
    assert [f.name for f in actor.fields] == [
        "id",
        "position",
        "stats",
        "color",
        "level",
        "rank",
        "anon_union",
        "waypoints",
    ]
    color = next(f for f in actor.fields if f.name == "color")
    assert isinstance(color.ty, RecordRef)
    anon = module.records[color.ty.id]
    assert anon.base_name is None and anon.anon_member == "color"
    union = next(f for f in actor.fields if f.name == "anon_union")
    assert isinstance(union.ty, RecordRef) and module.records[union.ty.id].kind == "union"


def test_std_templates() -> None:
    module = extract(FIXTURES / "std-templates" / "templates.h", "Templates", "x64-sysv")
    by_name = {f.name: f for f in module.records["Templates"].fields}
    assert by_name["scores"].ty == IntTy(4, True) and by_name["scores"].dims == (4,)
    assert by_name["table"].dims == (2, 3)
    assert by_name["best_time"].todos[0].code == "stl-container"
    pair = by_name["pair"].ty
    assert isinstance(pair, RecordRef)
    assert [f.name for f in module.records[pair.id].fields] == ["first", "second"]


def test_pointers_use_the_pointer_width() -> None:
    module = extract(FIXTURES / "basic-types" / "types.h", "BasicTypes", "msvc-x64")
    assert all(not isinstance(f.ty, PointerTy) for f in module.records["BasicTypes"].fields)


def test_c_headers() -> None:
    module = extract(FIXTURES / "c-header" / "legacy.h", "Shape", "x64-sysv", std="c11")
    shape = next(r for r in module.records.values() if r.name == "Shape")
    assert [f.name for f in shape.fields] == ["origin", "color", "visible", "label", "corners"]
    assert len(module.enums) == 1


@pytest.mark.parametrize("target", ["msvc-x64", "x64-sysv"])
def test_single_inheritance_and_vptr(target: str) -> None:
    module = extract(FIXTURES / "inheritance" / "classes.h", "World", target)
    player = module.records["Player"]
    names = [(f.name, f.member) for f in player.fields]
    assert names == [
        ("id", "id"),
        ("flags", "flags"),
        ("x", "x"),
        ("y", "y"),
        ("level", "level"),
        ("secret", None),  # private
    ]
    assert player.fields[0].notes == ("base Entity",)
    npc = module.records["Npc"]
    assert npc.fields[0].name == "vptr" and npc.fields[0].role == "vptr"
    assert npc.fields[0].todos[0].code == "virtual"
    mood = next(f for f in npc.fields if f.name == "mood")
    assert mood.offset_bits == (16 if target == "msvc-x64" else 10) * 8  # tail padding reuse
    shadow = module.records["Shadow"]
    assert [(f.name, f.member) for f in shadow.fields] == [
        ("id", None),
        ("flags", "flags"),
        ("id", "id"),
    ]


def test_unsupported_inheritance_is_opaque() -> None:
    module = extract(FIXTURES / "inheritance" / "classes.h", "World", "x64-sysv")
    for name in ("Multi", "Virtual"):
        record = module.records[name]
        assert record.kind == "opaque" and record.opaque_reason is not None
        assert record.opaque_reason.code == "inheritance"
    assert "(Entity, Mixin)" in module.records["Multi"].opaque_reason.message  # type: ignore[union-attr]


def test_empty_bases_are_skipped() -> None:
    def layout(record: Record) -> list[tuple[str, int]]:
        return [(f.name, f.offset_bits // 8) for f in record.fields]

    msvc = extract(FIXTURES / "inheritance" / "classes.h", "World", "msvc-x64")
    sysv = extract(FIXTURES / "inheritance" / "classes.h", "World", "x64-sysv")
    for module in (msvc, sysv):
        assert layout(module.records["Tagged"]) == [("id", 0), ("flags", 4), ("extra", 8)]
        assert module.records["Tagged"].fields[0].notes[-1] == "base Entity"
    # MSVC gives every empty base after the first one byte of its own.
    assert layout(msvc.records["Marked"]) == [("id", 4), ("flags", 8), ("extra", 12)]
    assert layout(sysv.records["Marked"]) == [("id", 0), ("flags", 4), ("extra", 8)]
    assert layout(msvc.records["OnlyTags"]) == [("value", 4)]
    assert layout(sysv.records["OnlyTags"]) == [("value", 0)]
    assert layout(msvc.records["Scripted"]) == [("vptr", 0), ("script", 8), ("level", 16)]
    assert layout(sysv.records["Scripted"]) == [("vptr", 0), ("script", 8), ("level", 10)]


def test_template_instance_bases() -> None:
    module = extract(FIXTURES / "inheritance" / "classes.h", "Templated", "x64-sysv")
    wrapped = module.records["Wrapper<double>"]
    assert [f.name for f in wrapped.fields] == ["id", "flags", "value"]
    over = module.records["Over<Actor>"]
    assert [f.name for f in over.fields] == ["id", "flags", "x", "y", "more"]
    assert over.fields[2].offset_bits == 64


def test_references_cannot_be_named() -> None:
    module = extract(FIXTURES / "unions-and-pointers" / "unions.h", "Record", "x64-sysv")
    by_name = {f.name: f for f in module.records["Record"].fields}
    assert by_name["ref"].member is None
    assert by_name["next"].member == "next"
