from __future__ import annotations

from pathlib import Path

import pytest

from ksygen import datafiles
from ksygen.diagnostics import KsygenError
from ksygen.limits import Limits

TARGET = """\
schema: ksygen-target/1
name: my-console
description: A console
triple: x86_64-unknown-linux-gnu
clang-args: [-fshort-wchar]
stl: libc++
"""


def error_of(text: str, parse: object = datafiles.parse_target) -> tuple[str, str, int | None]:
    with pytest.raises(KsygenError) as info:
        parse(text, "f.yaml")  # type: ignore[operator]
    d = info.value.diagnostics[0]
    return d.code, d.message, d.line


def test_bundled_targets() -> None:
    assert datafiles.bundled_target_names() == [
        "msvc-x64",
        "x64-sysv",
        "arm64-apple",
        "arm64-aapcs",
    ]
    triples = {n: datafiles.load_target(n).triple for n in datafiles.bundled_target_names()}
    assert triples == {
        "msvc-x64": "x86_64-pc-windows-msvc",
        "x64-sysv": "x86_64-unknown-linux-gnu",
        "arm64-apple": "arm64-apple-darwin",
        "arm64-aapcs": "aarch64-unknown-linux-gnu",
    }
    assert datafiles.load_target("x64-sysv").stl == "libstdc++"


def test_user_target_file(tmp_path: Path) -> None:
    path = tmp_path / "console.yaml"
    path.write_text(TARGET, encoding="utf-8")
    target = datafiles.load_target(str(path))
    assert target.name == "my-console"
    assert target.clang_args == ("-fshort-wchar",)
    assert target.stl == "libc++"


def test_unknown_target_name() -> None:
    with pytest.raises(KsygenError) as info:
        datafiles.load_target("nope")
    assert info.value.diagnostics[0].code == "data-file"


@pytest.mark.parametrize(
    ("text", "message", "line"),
    [
        (TARGET + "extra: 1\n", "unknown key 'extra'", 7),
        (TARGET.replace("name: my-console", "name: My Console"), "not valid", 2),
        (TARGET.replace("stl: libc++", "stl: stlport"), "stl", 6),
        (TARGET.replace("[-fshort-wchar]", "[-Xclang, -load]"), "not allowed", 5),
        (TARGET.replace("[-fshort-wchar]", "[-fplugin=x.dll]"), "not allowed", 5),
        (TARGET.replace("schema: ksygen-target/1", "schema: ksygen-target/2"), "schema", 1),
        ("name: x\nschema: ksygen-target/1\n", "first key", 1),
        (TARGET.replace("triple: x86_64-unknown-linux-gnu", "triple: [a]"), "not a string", 4),
        (TARGET.replace("name: my-console\n", ""), "missing key 'name'", 1),
        (TARGET + "name: again\n", "duplicate key", 7),
        ("a: &x 1\nb: *x\n", "anchors", 1),
        ("schema: [\n", "invalid YAML", None),
        ("", "empty", None),
        ("---\nschema: a\n---\nschema: b\n", "more than one", 3),
    ],
)
def test_target_errors(text: str, message: str, line: int | None) -> None:
    code, got, got_line = error_of(text)
    assert code == "data-file"
    assert message in got
    if line is not None:
        assert got_line == line


def test_oversized_file_is_a_limit_error(tmp_path: Path) -> None:
    path = tmp_path / "big.yaml"
    path.write_text(TARGET + "#" * 2000, encoding="utf-8")
    with pytest.raises(KsygenError) as info:
        datafiles.load_target(str(path), Limits(data_file_bytes=1000))
    assert info.value.diagnostics[0].code == "limit"


def test_deep_nesting_is_a_limit_error() -> None:
    text = "schema: ksygen-target/1\nx: " + "[" * 100 + "]" * 100 + "\n"
    with pytest.raises(KsygenError) as info:
        datafiles.parse_target(text, "f.yaml")
    assert info.value.diagnostics[0].code == "limit"


def test_not_utf8(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_bytes(b"schema: \xff\n")
    with pytest.raises(KsygenError) as info:
        datafiles.load_target(str(path))
    assert "not UTF-8" in info.value.diagnostics[0].message


STL = """\
schema: ksygen-stl/1
name: msvc
pointer-bits: 64
types:
  std::basic_string: { size: 32, align: 8 }
  std::vector: { size: 24, align: 8 }
"""


def test_stl_file() -> None:
    model = datafiles.parse_stl(STL, "s.yaml")
    assert model.types["std::vector"] == (24, 8)
    _, message, _ = error_of(
        STL.replace("align: 8 }\n  std::vector", "align: 3 }\n  std::vector"), datafiles.parse_stl
    )
    assert "power of two" in message
    _, message, _ = error_of(
        STL.replace("pointer-bits: 64", "pointer-bits: 48"), datafiles.parse_stl
    )
    assert "32 or 64" in message
    model = datafiles.parse_stl(STL + "  std::vector<bool>: { size: 40, align: 8 }\n", "s.yaml")
    assert model.types["std::vector<bool>"] == (40, 8)
    for key in ("vector", "game::Array", "std::vector<int, int>", "std::vector<bool"):
        _, message, _ = error_of(STL.replace("std::vector", key), datafiles.parse_stl)
        assert "not a class template in std" in message


def test_bundled_stl_models_cover_the_same_classes() -> None:
    models = [datafiles.load_stl(name) for name in datafiles.STL_NAMES]
    assert [m.name for m in models] == ["msvc", "libstdc++", "libc++"]
    for model in models:
        assert model.pointer_bits == 64
        assert set(model.types) == set(models[0].types)
        assert all(align == 8 and size % 8 == 0 for size, align in model.types.values())


MAP = """\
schema: ksygen-types/1
name: ue5
description: test
macros:
  - UCLASS(...)
  - GENERATED_BODY()
macro-patterns:
  - "[A-Z0-9_]+_API"
stub-includes:
  - "*.generated.h"
  - CoreMinimal.h
types:
  int32: { ksy: s4 }
  FVector:
    fields:
      - { name: X, ksy: f8 }
      - { name: Y, ksy: f8 }
      - { name: Z, ksy: f8 }
    size: 24
    align: 8
  FBox:
    fields:
      - { name: Min, type: FVector }
      - { name: Max, type: FVector }
    size: 48
    align: 8
    key-candidate: true
  TArray:
    template-params: 2
    opaque: { size: 16, align: 8 }
    todo: TArray holds a pointer and a count
  TStaticArray:
    template-params: 3
    array: { element-param: 0, count-param: 1 }
  FName:
    ksy: u8
    declare: false
    warn: FName is an index
"""


def test_type_map() -> None:
    type_map = datafiles.parse_type_map(MAP, "m.yaml")
    assert type_map.macros == ("UCLASS(...)", "GENERATED_BODY()")
    assert type_map.types["int32"].kind == "ksy"
    assert type_map.types["FVector"].size == 24
    assert type_map.types["FBox"].key_candidate
    assert type_map.types["TArray"].todo == "TArray holds a pointer and a count"
    assert type_map.types["TStaticArray"].count_param == 1
    assert not type_map.types["FName"].declare
    merged = datafiles.merge_type_maps([type_map])
    assert set(merged) == set(type_map.types)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("int32: { ksy: s4 }", "int32: { ksy: s3 }"), "primitive"),
        (("int32: { ksy: s4 }", "int32: { ksy: s4, size: 4 }"), "only for entries with fields"),
        (
            ("int32: { ksy: s4 }", "int32: { ksy: s4, opaque: { size: 4, align: 4 } }"),
            "exactly one",
        ),
        (('"[A-Z0-9_]+_API"', '"(a+)+b"'), "not allowed"),
        (("UCLASS(...)", "UCLASS(;)"), "not valid"),
        (("    template-params: 3\n    array", "    array"), "template-params"),
        (("count-param: 1", "count-param: 0"), "two different parameters"),
        (("count-param: 1", "count-param: 3"), "below template-params"),
        (("  int32: { ksy: s4 }", "  std::string: { ksy: s4 }"), "STL model"),
    ],
)
def test_type_map_errors(change: tuple[str, str], message: str) -> None:
    text = MAP.replace(*change)
    assert text != MAP
    _, got, _ = error_of(text, datafiles.parse_type_map)
    assert message in got


def test_map_field_types_must_exist() -> None:
    text = MAP.replace("type: FVector }\n      - { name: Max", "type: FVec }\n      - { name: Max")
    with pytest.raises(KsygenError) as info:
        datafiles.merge_type_maps([datafiles.parse_type_map(text, "m.yaml")])
    assert "FVec" in info.value.diagnostics[0].message


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            ("type: FVector }\n      - { name: Max", "type: TArray }\n      - { name: Max"),
            "template",
        ),
        (
            ("{ name: X, ksy: f8 }", "{ name: X, type: FBox }"),
            "contain each other (FVector -> FBox -> FVector)",
        ),
    ],
)
def test_map_field_type_errors(change: tuple[str, str], message: str) -> None:
    text = MAP.replace(*change)
    assert text != MAP
    with pytest.raises(KsygenError) as info:
        datafiles.merge_type_maps([datafiles.parse_type_map(text, "m.yaml")])
    assert message in info.value.diagnostics[0].message


def test_combined_maps() -> None:
    second = datafiles.parse_type_map(
        "schema: ksygen-types/1\nname: b\nmacros: [UCLASS(x), USTRUCT()]\n"
        'macro-patterns: ["[A-Z0-9_]+_API", "X_[A-Z]+"]\n',
        "b.yaml",
    )
    combined = datafiles.combine_type_maps([datafiles.parse_type_map(MAP, "a.yaml"), second])
    assert combined.names == ("ue5", "b")
    assert combined.macros == ("UCLASS(x)", "GENERATED_BODY()", "USTRUCT()")
    assert combined.macro_patterns == ("[A-Z0-9_]+_API", "X_[A-Z]+")
    assert combined.stub_includes == ("*.generated.h", "CoreMinimal.h")
    assert combined.types["FVector"].line == 14  # the line of the key


def test_user_map_label(tmp_path: Path) -> None:
    path = tmp_path / "m.yaml"
    path.write_text("schema: ksygen-types/1\nname: m\ntypes:\n  x: { ksy: s5 }\n", "utf-8")
    with pytest.raises(KsygenError) as info:
        datafiles.load_type_map(str(path), label="maps/m.yaml")
    assert info.value.diagnostics[0].file == "maps/m.yaml"


def test_later_maps_win() -> None:
    first = datafiles.parse_type_map(MAP, "a.yaml")
    second = datafiles.parse_type_map(
        "schema: ksygen-types/1\nname: b\ntypes:\n  int32: { ksy: u4 }\n", "b.yaml"
    )
    assert datafiles.merge_type_maps([first, second])["int32"].ksy == "u4"


def test_compare_names() -> None:
    names = datafiles.load_compare_names()
    assert names.key_fields[0] == "id"
    assert "*_at" in names.time_names
