from __future__ import annotations

import json

import pytest

from ksygen.diagnostics import Diagnostic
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
    check_invariants,
    is_flag_values,
    module_from_json,
    module_to_json,
)


def sample() -> Module:
    enum = EnumDef(
        id="E",
        name="ns::E",
        base_name="E",
        underlying=IntTy(1, False),
        values=[("A", 0), ("B", 1), ("C", 1)],
        flags=False,
        source=SourceLoc("t.h", 1, 1),
    )
    inner = Record(
        id="In",
        name="In",
        kind="union",
        size=4,
        align=4,
        base_name="In",
        fields=[Field("i", 0, 32, IntTy(4, True)), Field("f", 0, 32, FloatTy(4))],
    )
    root = Record(
        id="R",
        name="R",
        kind="struct",
        size=40,
        align=8,
        base_name="R",
        source=SourceLoc("t.h", 2, 8),
        fields=[
            Field("b", 0, 1, BoolTy(1), bitfield=True),
            Field("e", 8, 8, EnumRef("E")),
            Field("c", 16, 16, CharTy(1, True), dims=(2,), notes=("x",)),
            Field("u", 32, 32, RecordRef("In"), role="union"),
            Field("p", 64, 64, PointerTy(8), role="pointer", todos=(Todo("pointer", "p"),)),
            Field("x", 128, 128, BytesTy(16, "long-double")),
            Field("flex", 256, 0, IntTy(1, False), flexible=True),
        ],
    )
    return Module(
        target="msvc-x64",
        triple="x86_64-pc-windows-msvc",
        root="R",
        records={"R": root, "In": inner},
        enums={"E": enum},
        diagnostics=[Diagnostic.of("path", "p", file="a.h", line=1)],
    )


def test_json_round_trip() -> None:
    module = sample()
    text = json.dumps(module_to_json(module))
    again = module_from_json(json.loads(text))
    assert again == module


def test_aliases_and_flags() -> None:
    enum = sample().enums["E"]
    assert enum.aliases == {1: ["C"]}
    assert is_flag_values([("A", 1), ("B", 2), ("C", 4), ("N", 0)])
    assert not is_flag_values([("A", 1), ("B", 3)])
    assert not is_flag_values([("N", 0)])
    assert not is_flag_values([("N", 0), ("A", 1), ("B", 2)])


def test_sound_module_has_no_problems() -> None:
    assert check_invariants(sample()) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda m: setattr(m.records["R"].fields[1], "offset_bits", 4), "inside a byte"),
        (lambda m: setattr(m.records["R"].fields[1], "offset_bits", 0), "overlaps"),
        (lambda m: setattr(m.records["R"], "size", 4), "ends past the end"),
        (lambda m: setattr(m.records["In"].fields[1], "offset_bits", 8), "not at offset 0"),
        (lambda m: setattr(m.records["R"].fields[0], "size_bits", 65), "not in 1..64"),
        (lambda m: setattr(m.records["R"].fields[0], "ty", FloatTy(4)), "not an integer"),
        (lambda m: setattr(m.records["R"].fields[2], "dims", (0,)), "not positive"),
        (lambda m: setattr(m.records["R"].fields[3], "ty", RecordRef("Nope")), "unknown record"),
        (lambda m: setattr(m.records["R"].fields[1], "ty", EnumRef("Nope")), "unknown enum"),
        (lambda m: setattr(m, "root", "Nope"), "root"),
        (lambda m: m.records["R"].fields.reverse(), "not sorted"),
        (lambda m: setattr(m.records["R"].fields[2], "size_bits", 15), "whole bytes"),
    ],
)
def test_every_invariant(change: object, expected: str) -> None:
    module = sample()
    change(module)  # type: ignore[operator]
    problems = check_invariants(module)
    assert any(expected in p for p in problems), problems


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {"target": "t"},
        {
            "target": "t",
            "triple": "x",
            "root": "R",
            "extra_roots": [],
            "records": [{"id": 1}],
            "enums": [],
            "diagnostics": [],
        },
        {
            "target": "t",
            "triple": "x",
            "root": "R",
            "extra_roots": [],
            "records": [],
            "enums": [],
            "diagnostics": [{"code": "nope", "message": "m"}],
        },
    ],
)
def test_malformed_json_is_rejected(bad: object) -> None:
    with pytest.raises(ValueError):
        module_from_json(bad)


def test_bad_type_kind_is_rejected() -> None:
    data = module_to_json(sample())
    data["records"][0]["fields"][0]["ty"] = {"kind": "weird"}  # type: ignore[index]
    with pytest.raises(ValueError):
        module_from_json(data)
