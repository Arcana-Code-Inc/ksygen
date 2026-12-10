"""Type maps: the stub header, macros and macro patterns, stubbed includes, and how each kind
of entry is extracted."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ksygen import datafiles
from ksygen.diagnostics import KsygenError
from ksygen.frontends.cpp import CppOptions, build_request, parse
from ksygen.frontends.cpp.virtual_files import map_header
from ksygen.model import FloatTy, IntTy, Module, RecordRef
from tests.conftest import FIXTURES, TARGETS

MAP = """\
schema: ksygen-types/1
name: test-map
macros: [REFLECT(...), BODY()]
macro-patterns: ["[A-Z]+_API"]
stub-includes: ["engine/*.h", Shadowed.h]
types:
  int32: { ksy: s4 }
  game::Handle: { ksy: u4 }
  Vec2:
    fields: [{ name: X, ksy: f4 }, { name: Y, ksy: f4 }]
    size: 8
    align: 4
  Rect:
    fields: [{ name: Min, type: Vec2 }, { name: Max, type: Vec2 }, { name: Id, type: int32 }]
    size: 20
    align: 4
  Blob: { opaque: { size: 16, align: 8 }, todo: Blob is a handle }
  Ref: { template-params: 2, opaque: { size: 8, align: 8 } }
  Small: { template-params: 3, array: { element-param: 0, count-param: 1 } }
  Flag: { template-params: 1, ksy: u1, warn: Flag wraps a byte }
"""


def maps(*texts: str) -> datafiles.CombinedMaps:
    return datafiles.combine_type_maps(
        [datafiles.parse_type_map(t, f"m{i}.yaml") for i, t in enumerate(texts)]
    )


def extract(
    tmp_path: Path,
    header: str,
    root: str = "Root",
    *,
    map_texts: tuple[str, ...] = (MAP,),
    target: str = "msvc-x64",
    **kw: object,
) -> Module:
    (tmp_path / "h.h").write_text(header, encoding="utf-8")
    options = CppOptions(
        headers=["h.h"],
        target=datafiles.load_target(target),
        root=root,
        cwd=tmp_path,
        source_root=tmp_path,
        maps=maps(*map_texts),
        **kw,  # type: ignore[arg-type]
    )
    return parse(options).module


def error(tmp_path: Path, header: str, *map_texts: str, **kw: Any) -> tuple[str, str, int]:
    with pytest.raises(KsygenError) as info:
        extract(tmp_path, header, map_texts=map_texts or (MAP,), **kw)
    diagnostic = info.value.diagnostics[0]
    return diagnostic.code, diagnostic.message, diagnostic.line or 0


def test_stub_header_cpp() -> None:
    text = map_header(maps(MAP), c=False)
    assert "#define REFLECT(...)\n#define BODY()\n" in text
    assert "namespace game { typedef unsigned int Handle; }" in text
    assert "static_assert(sizeof(Vec2) == 8 && alignof(Vec2) == 4," in text
    # Rect's fields come after Vec2 and int32, which they use.
    assert text.index("struct Vec2") < text.index("struct Rect")
    assert "      ::Vec2 Min;" in text
    assert "template <class T0 = void, class T1 = void> struct Ref {" in text
    assert "template <class T0, unsigned long long T1, class T2 = void> struct Small {" in text
    assert "template <class T0 = void> struct Flag {" in text


def test_stub_header_c_skips_what_c_cannot_name() -> None:
    text = map_header(maps(MAP), c=True)
    assert "typedef int int32;" in text
    assert "typedef struct Vec2 {" in text and "} Vec2;" in text
    assert "_Static_assert(sizeof(Vec2) == 8 && _Alignof(Vec2) == 4," in text
    assert "_Alignas(8) unsigned char __ksygen_bytes[16];" in text
    for skipped in ("Handle", "Ref", "Small", "Flag"):
        assert f" {skipped} " not in text


def test_stub_of_a_field_whose_type_is_not_declared() -> None:
    text = MAP.replace("  Vec2:\n", "  Vec2:\n    declare: false\n")
    with pytest.raises(KsygenError) as info:
        map_header(maps(text), c=False)
    assert "Vec2 is not declared" in info.value.diagnostics[0].message
    # A primitive alias that is not declared is written as its primitive.
    text = MAP.replace("int32: { ksy: s4 }", "int32: { ksy: s4, declare: false }")
    assert "      int Id;" in map_header(maps(text), c=False)


def test_request(tmp_path: Path) -> None:
    (tmp_path / "h.h").write_text("struct Root { int a; };\n", encoding="utf-8")
    options = CppOptions(
        headers=["h.h"],
        target=datafiles.load_target("msvc-x64"),
        root="Root",
        cwd=tmp_path,
        source_root=tmp_path,
    )
    assert build_request(options)["type_map"] is None
    options.maps = maps(MAP)
    request = build_request(options)["type_map"]
    assert request["macro_patterns"] == ["[A-Z]+_API"]
    assert request["entries"]["Vec2"]["fields"][0] == {"name": "X", "ksy": "f4", "type": None}


HEADER = """\
#include "engine/Core.h"
namespace game {
struct GAME_API Root {
    BODY()
    REFLECT(Save) int32 version;
    Handle handle;
    Vec2 position;
    Rect area[2];
    Blob blob;
    Ref<Root, int> ref;
    Small<Vec2, 3> path;
    Small<int32, 4> grid[2];
    Flag<Root> flag;
};
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_every_kind_of_entry(tmp_path: Path, target: str) -> None:
    module = extract(tmp_path, HEADER, "game::Root", target=target)
    root = {f.name: f for f in module.records["game::Root"].fields}
    assert root["version"].ty == IntTy(4, True) and root["version"].notes == ("typedef int32",)
    assert root["handle"].ty == IntTy(4, False)
    assert root["position"].ty == RecordRef("Vec2")
    assert root["area"].dims == (2,) and root["area"].ty == RecordRef("Rect")
    assert module.records["Blob"].kind == "opaque"
    assert module.records["Blob"].opaque_reason is not None
    assert module.records["Blob"].opaque_reason.message == "Blob is a handle"
    assert module.records["Ref<game::Root, int>"].kind == "opaque"
    assert root["path"].ty == RecordRef("Vec2") and root["path"].dims == (3,)
    assert root["grid"].ty == IntTy(4, True) and root["grid"].dims == (2, 4)
    assert root["grid"].notes[0] == "Small<int, 4>"
    assert root["flag"].ty == IntTy(1, False)
    assert [t.code for t in root["flag"].todos] == ["map-warn"]
    vec2 = module.records["Vec2"]
    assert [(f.name, f.offset_bits, f.ty, f.member) for f in vec2.fields] == [
        ("X", 0, FloatTy(4), "X"),
        ("Y", 32, FloatTy(4), "Y"),
    ]
    assert vec2.source is not None and (vec2.source.file, vec2.source.line) == ("m0.yaml", 9)
    rect = module.records["Rect"]
    assert [(f.name, f.offset_bits, f.ty) for f in rect.fields] == [
        ("Min", 0, RecordRef("Vec2")),
        ("Max", 64, RecordRef("Vec2")),
        ("Id", 128, IntTy(4, True)),
    ]
    assert module.blanked_macros == ["GAME_API"]


def test_later_maps_win(tmp_path: Path) -> None:
    later = "schema: ksygen-types/1\nname: later\ntypes:\n  int32: { ksy: u4 }\n"
    module = extract(tmp_path, "struct Root { int32 a; };\n", map_texts=(MAP, later))
    assert module.records["Root"].fields[0].ty == IntTy(4, False)


def test_declared_by_the_headers(tmp_path: Path) -> None:
    text = MAP + (
        "  Color: { opaque: { size: 4, align: 1 }, declare: false }\n"
        "  Count: { ksy: u2, declare: false }\n"
        "  Pair:\n"
        "    declare: false\n"
        "    fields: [{ name: second, ksy: u4 }, { name: first, ksy: s4 }]\n"
        "    size: 8\n"
        "    align: 4\n"
    )
    header = (
        "struct Color { unsigned char r, g, b, a; };\n"
        "typedef short Count;\n"
        "struct Pair { int first; int second; int extra; };\n"
        "struct Root { Color c; Count n; Pair p; };\n"
    )
    code, message, line = error(tmp_path, header, text)
    assert code == "data-file" and "Pair has size 12" in message
    assert line == text.splitlines().index("  Pair:") + 1
    header = header.replace(" int extra;", "")
    module = extract(tmp_path, header, map_texts=(text,))
    assert module.records["Color"].kind == "opaque"
    assert module.records["Color"].source is not None
    assert module.records["Color"].source.file == "h.h"  # declared in the headers
    root = module.records["Root"].fields
    assert root[1].ty == IntTy(2, False)  # the map's u2, not the header's short
    pair = module.records["Pair"].fields
    assert [(f.name, f.offset_bits, f.ty) for f in pair] == [
        ("first", 0, IntTy(4, True)),
        ("second", 32, IntTy(4, False)),
    ]


@pytest.mark.parametrize(
    ("entry", "header", "message"),
    [
        ("Wide: { ksy: u2, declare: false }", "typedef int Wide;", "Wide is 4 bytes"),
        (
            "Two:\n    declare: false\n    fields: [{ name: z, ksy: u4 }]\n"
            "    size: 4\n    align: 4",
            "struct Two { int a; };",
            "Two has no field z",
        ),
        (
            "Arr: { template-params: 2, array: { element-param: 0, count-param: 1 }, "
            "declare: false }",
            "template <class T, int N> struct Arr { T a[N]; int n; };",
            "is 12 bytes, not 2 elements",
        ),
    ],
    ids=["size", "field", "array"],
)
def test_map_and_header_disagree(tmp_path: Path, entry: str, header: str, message: str) -> None:
    text = f"schema: ksygen-types/1\nname: m\ntypes:\n  {entry}\n"
    use = {"Wide": "Wide w;", "Two": "Two t;", "Arr": "Arr<int, 2> a;"}[
        entry.split(":", maxsplit=1)[0]
    ]
    code, got, line = error(tmp_path, f"{header}\nstruct Root {{ {use} }};\n", text)
    assert code == "data-file"
    assert message in got
    assert line == 4


def test_stubs_that_do_not_compile(tmp_path: Path) -> None:
    text = MAP.replace("size: 8\n    align: 4", "size: 4\n    align: 4", 1)
    code, message, _ = error(tmp_path, "struct Root { int32 a; };\n", text)
    assert code == "data-file"
    assert "type Vec2 of m0.yaml: the fields do not fit size 4 and alignment 4" in message


def test_stubbed_includes(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "Shadowed.h").write_text("this is not C++\n", encoding="utf-8")
    header = (
        '#include "engine/Core.h"\n#include <engine/Other.h>\n#include "Shadowed.h"\n'
        "struct Root { int32 a; };\n"
    )
    module = extract(tmp_path, header, includes=["real"])
    assert module.records["Root"].size == 4
    assert not any(d.code == "stub-include" for d in module.diagnostics)
    # An include that matches no pattern is still missing.
    code, _, _ = error(tmp_path, '#include "game/Other.h"\nstruct Root { int a; };\n')
    assert code == "missing-include"


def test_unmapped_type_from_a_stubbed_include(tmp_path: Path) -> None:
    header = '#include "engine/Core.h"\nstruct Root { int32 a; EngineThing b; };\n'
    code, message, _ = error(tmp_path, header)
    assert code == "unknown-type"
    assert "EngineThing" in message


def test_macro_patterns_only_blank_names_in_the_input(tmp_path: Path) -> None:
    header = "struct GAME_API Root { int AUDIO_API_COUNT; };\n"
    module = extract(tmp_path, header)
    assert module.blanked_macros == ["GAME_API"]
    assert module.records["Root"].fields[0].name == "AUDIO_API_COUNT"


def test_c_headers(tmp_path: Path) -> None:
    header = "typedef struct Root { int32 a; Vec2 v; Blob b; } Root;\n"
    module = extract(tmp_path, header, std="c11")
    fields = {f.name: f for f in module.records[module.root].fields}
    assert fields["a"].ty == IntTy(4, True)
    assert fields["v"].ty == RecordRef("struct Vec2")  # C spells the tag
    assert module.records["struct Blob"].kind == "opaque"


def test_fixture_uses_only_mapped_types() -> None:
    folder = FIXTURES / "type-map"
    module = parse(
        CppOptions(
            headers=["game.h"],
            target=datafiles.load_target("x64-sysv"),
            root="game::SaveSlot",
            cwd=folder,
            source_root=folder,
            maps=datafiles.combine_type_maps(
                [datafiles.load_type_map(str(folder / "types.yaml"), label="types.yaml")]
            ),
        )
    ).module
    assert module.records["game::SaveSlot"].size == 192
