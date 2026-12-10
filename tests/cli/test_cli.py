"""End-to-end CLI tests: options, stdin/stdout, --check, --strict, diagnostics, exit codes."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from ksygen import __version__
from tests.conftest import FIXTURES, CliResult

Run = Callable[..., CliResult]

SIMPLE = """\
#include <cstdint>
struct Simple { uint32_t m_count; char name[4]; int *next; };
"""


@pytest.fixture
def work(tmp_path: Path) -> Path:
    (tmp_path / "simple.h").write_text(SIMPLE, encoding="utf-8")
    return tmp_path


def test_version(run_cli: Run) -> None:
    result = run_cli(["--version"])
    assert result.code == 0
    assert result.stdout.startswith(f"ksygen {__version__} (libclang ")


def test_targets(run_cli: Run) -> None:
    result = run_cli(["targets"])
    assert result.code == 0
    lines = result.stdout.splitlines()
    assert [line.split()[0] for line in lines] == [
        "msvc-x64",
        "x64-sysv",
        "arm64-apple",
        "arm64-aapcs",
    ]
    assert "x86_64-pc-windows-msvc" in lines[0]


def test_presets(run_cli: Run) -> None:
    assert run_cli(["presets"]).code == 0


def test_no_command_is_a_usage_error(run_cli: Run) -> None:
    assert run_cli([]).code == 3


def test_stdout_and_file_output(run_cli: Run, work: Path) -> None:
    result = run_cli(["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple"], cwd=work)
    assert result.code == 0
    assert "meta:\n  id: simple\n" in result.stdout
    assert "# Regenerate: ksygen cpp simple.h --target msvc-x64 --root Simple\n" in result.stdout
    assert "simple.h:2:54: warning[pointer]" in result.stderr
    result = run_cli(
        ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "-o", "out.ksy"], cwd=work
    )
    assert result.code == 0 and result.stdout == ""
    data = (work / "out.ksy").read_bytes()
    assert b"\r" not in data and data.endswith(b"\n")
    assert b"-o out.ksy" in data


def test_stdin(run_cli: Run, work: Path) -> None:
    result = run_cli(
        ["cpp", "-", "--target", "x64-sysv", "--root", "Simple"], cwd=work, stdin=SIMPLE
    )
    assert result.code == 0, result.stderr
    assert "from <stdin> (target x64-sysv)" in result.stdout
    assert "doc: <stdin>:2" in result.stdout


def test_check(run_cli: Run, work: Path) -> None:
    argv = ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "-o", "out.ksy"]
    missing = run_cli([*argv, "--check"], cwd=work)
    assert missing.code == 1
    assert missing.stderr.splitlines()[-1] == "note[check]: out.ksy does not exist"
    assert run_cli(argv, cwd=work).code == 0
    before = (work / "out.ksy").read_bytes()
    same = run_cli([*argv, "--check"], cwd=work)
    assert same.code == 0 and "[check]" not in same.stderr
    (work / "out.ksy").write_bytes(before + b"# changed\n")
    changed = run_cli([*argv, "--check"], cwd=work)
    assert changed.code == 1 and changed.stdout == ""
    assert changed.stderr.splitlines()[-1] == (
        "note[check]: out.ksy differs from what ksygen would write"
    )
    as_json = run_cli([*argv, "--check", "--diagnostics", "json"], cwd=work)
    lines = [json.loads(line) for line in as_json.stderr.splitlines()]
    assert lines[-2]["code"] == "check" and lines[-1]["summary"]["notes"] >= 1
    assert (work / "out.ksy").read_bytes() == before + b"# changed\n"  # --check writes nothing
    (work / "out.ksy").unlink()
    (work / "out.ksy").mkdir()
    unreadable = run_cli([*argv, "--check"], cwd=work)
    assert unreadable.code == 1 and "out.ksy cannot be read: " in unreadable.stderr


def test_check_needs_an_output_file(run_cli: Run, work: Path) -> None:
    result = run_cli(
        ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--check"], cwd=work
    )
    assert result.code == 3


def test_strict(run_cli: Run, work: Path) -> None:
    argv = ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--strict"]
    assert run_cli(argv, cwd=work).code == 1
    (work / "clean.h").write_text("struct Clean { int a; };\n", encoding="utf-8")
    assert (
        run_cli(
            ["cpp", "clean.h", "--target", "msvc-x64", "--root", "Clean", "--strict"], cwd=work
        ).code
        == 0
    )


def test_json_diagnostics(run_cli: Run, work: Path) -> None:
    argv = ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--diagnostics", "json"]
    result = run_cli(argv, cwd=work)
    lines = [json.loads(line) for line in result.stderr.splitlines()]
    assert lines[-1] == {"summary": {"errors": 0, "warnings": 1, "notes": 1}}
    pointer = lines[0]
    assert pointer["code"] == "pointer"
    assert pointer["file"] == "simple.h" and pointer["line"] == 2
    assert pointer["item"] == "simple.next"


def test_id_encoding_and_prefixes(run_cli: Run, work: Path) -> None:
    base = ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple"]
    out = run_cli([*base, "--id", "my_save", "--encoding", "Shift_JIS"], cwd=work).stdout
    assert "  id: my_save\n" in out and "  encoding: Shift_JIS\n" in out
    assert "--encoding Shift_JIS --id my_save" in out
    out = run_cli([*base, "--no-strip-prefix"], cwd=work).stdout
    assert "- id: m_count\n" in out and "--no-strip-prefix" in out
    out = run_cli([*base, "--strip-prefix", "m_c"], cwd=work).stdout
    assert "- id: ount\n" in out
    assert run_cli([*base, "--id", "Bad-Id"], cwd=work).code == 3


def test_endian_override(run_cli: Run, work: Path) -> None:
    out = run_cli(
        ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--endian", "be"], cwd=work
    ).stdout
    assert "  endian: be\n" in out


def test_stl_model(run_cli: Run, work: Path) -> None:
    (work / "names.h").write_text(
        "#include <string>\nstruct Names { std::string first; };\n", encoding="utf-8"
    )
    argv = ["cpp", "names.h", "--target", "msvc-x64", "--root", "Names"]
    default = run_cli(argv, cwd=work)
    assert "    size: 32\n" in default.stdout and "--stl" not in default.stdout
    assert "warning[stl-container]" in default.stderr and "msvc STL model" in default.stderr
    other = run_cli([*argv, "--stl", "libc++"], cwd=work)
    assert "    size: 24\n" in other.stdout
    assert "--root Names --stl libc++\n" in other.stdout


GAME = """\
#include "Engine/Core.h"
#include <Missing>
#ifndef ENGINE_CORE
#include "only_without_core.h"
#endif
struct Game { int level; };
"""


def test_stub_missing_includes(run_cli: Run, work: Path) -> None:
    (work / "game.h").write_text(GAME, encoding="utf-8")
    argv = ["cpp", "game.h", "--target", "msvc-x64", "--root", "Game"]
    plain = run_cli(argv, cwd=work)
    assert plain.code == 2 and "game.h:1:10: error[missing-include]" in plain.stderr
    stubbed = run_cli([*argv, "--stub-missing-includes"], cwd=work)
    assert stubbed.code == 0, stubbed.stderr
    assert stubbed.stderr.count("warning[stub-include]") == 3
    assert (
        "game.h:1:10: warning[stub-include]: Engine/Core.h was not found "
        "and is read as an empty file"
    ) in stubbed.stderr
    assert "only_without_core.h was not found" in stubbed.stderr
    assert "--root Game --stub-missing-includes\n" in stubbed.stdout
    assert not (work / "Engine").exists()


def test_stubs_need_plain_names_and_known_types(run_cli: Run, work: Path) -> None:
    (work / "sub").mkdir()
    (work / "sub" / "up.h").write_text(
        '#include "../outside.h"\nstruct Up { int x; };\n', encoding="utf-8"
    )
    result = run_cli(
        ["cpp", "sub/up.h", "--target", "msvc-x64", "--root", "Up", "--stub-missing-includes"],
        cwd=work,
    )
    assert result.code == 2 and "error[missing-include]" in result.stderr
    assert not (work / "outside.h").exists()
    (work / "uses.h").write_text(
        '#include "Engine/Math.h"\nstruct Uses { FVector position; };\n', encoding="utf-8"
    )
    result = run_cli(
        ["cpp", "uses.h", "--target", "msvc-x64", "--root", "Uses", "--stub-missing-includes"],
        cwd=work,
    )
    assert result.code == 2
    assert "uses.h:2:15: error[unknown-type]: unknown type name 'FVector'" in result.stderr


def test_system_headers_option(run_cli: Run, work: Path) -> None:
    (work / "plain.h").write_text("struct Plain { int a; };\n", encoding="utf-8")
    argv = ["cpp", "plain.h", "--target", "msvc-x64", "--root", "Plain", "--system-headers"]
    result = run_cli(argv, cwd=work)
    assert result.code == 0, result.stderr
    assert "--root Plain --system-headers\n" in result.stdout
    conflict = run_cli([*argv, "--stl", "msvc"], cwd=work)
    assert conflict.code == 3 and "--system-headers" in conflict.stderr


def test_clang_arg(run_cli: Run, work: Path) -> None:
    (work / "sized.h").write_text("struct Sized { short v[COUNT]; };\n", encoding="utf-8")
    argv = ["cpp", "sized.h", "--target", "msvc-x64", "--root", "Sized", "--clang-arg=-DCOUNT=3"]
    result = run_cli(argv, cwd=work)
    assert result.code == 0, result.stderr
    assert "repeat-expr: 3\n" in result.stdout
    assert "--root Sized --clang-arg=-DCOUNT=3\n" in result.stdout


MAP = """\
schema: ksygen-types/1
name: game
macro-patterns: ["[A-Z]+_API"]
types:
  int32: { ksy: s4 }
  Vec2:
    fields: [{ name: X, ksy: f4 }, { name: Y, ksy: f4 }]
    size: 8
    align: 4
"""


def test_type_maps(run_cli: Run, work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (work / "maps").mkdir()
    (work / "maps" / "game.yaml").write_text(MAP, encoding="utf-8")
    (work / "later.yaml").write_text(
        "schema: ksygen-types/1\nname: later\ntypes:\n  int32: { ksy: u4 }\n", encoding="utf-8"
    )
    (work / "pos.h").write_text("struct GAME_API Pos { int32 n; Vec2 at; };\n", encoding="utf-8")
    argv = ["cpp", "pos.h", "--target", "msvc-x64", "--root", "Pos", "--map", "maps/game.yaml"]
    result = run_cli(argv, cwd=work)
    assert result.code == 0, result.stderr
    assert "(target msvc-x64). Review" in result.stdout
    assert "--root Pos --map maps/game.yaml\n" in result.stdout
    assert "    type: s4\n" in result.stdout
    assert "    doc: Vec2, maps/game.yaml:6\n" in result.stdout
    later = run_cli([*argv, "--map", "later.yaml"], cwd=work)
    assert "    type: u4\n" in later.stdout
    # Presets come first in the header line and the regenerate line, and user maps win.
    from ksygen import datafiles

    preset = datafiles.parse_type_map(MAP.replace("ksy: s4", "ksy: u4"), "<ksygen>/demo.yaml")
    monkeypatch.setattr(datafiles, "load_preset", lambda name: preset)
    mixed = run_cli([*argv, "--preset", "demo"], cwd=work)
    assert "(target msvc-x64, presets demo). Review" in mixed.stdout
    assert "--root Pos --preset demo --map maps/game.yaml\n" in mixed.stdout
    assert "    type: s4\n" in mixed.stdout


def test_unknown_preset_and_bad_map(run_cli: Run, work: Path) -> None:
    argv = ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple"]
    unknown = run_cli([*argv, "--preset", "nope"], cwd=work)
    assert unknown.code == 2 and "error[data-file]: unknown preset 'nope'" in unknown.stderr
    (work / "bad.yaml").write_text("schema: ksygen-types/1\nname: Bad\n", encoding="utf-8")
    bad = run_cli([*argv, "--map", "bad.yaml"], cwd=work)
    assert bad.code == 2 and "bad.yaml:2: error[data-file]" in bad.stderr


def test_harness_writes_the_map_stubs(run_cli: Run, work: Path) -> None:
    (work / "game.yaml").write_text(MAP, encoding="utf-8")
    (work / "pos.h").write_text("struct GAME_API Pos { int32 n; Vec2 at; };\n", encoding="utf-8")
    argv = ["harness", "pos.h", "--target", "msvc-x64", "--root", "Pos", "--map", "game.yaml"]
    result = run_cli([*argv, "-o", "checks.cpp", "--bit-samples", "samples"], cwd=work)
    assert result.code == 0, result.stderr
    for name in ("checks.cpp", "samples/samples.cpp"):
        text = (work / name).read_text(encoding="utf-8")
        stubs = text.index("typedef int int32;")
        assert text.index("#define GAME_API\n") > stubs
        assert text.index('#include "pos.h"') > stubs
    assert "offsetof(Vec2, X) == 0" in (work / "checks.cpp").read_text(encoding="utf-8")


def test_compile_commands(run_cli: Run, work: Path) -> None:
    (work / "src").mkdir()
    (work / "inc").mkdir()
    (work / "inc" / "dep.h").write_text("struct Dep { short d[N]; };\n", encoding="utf-8")
    (work / "src" / "game.h").write_text(
        '#include "dep.h"\n#ifdef GONE\n#error GONE\n#endif\n'
        "struct Game { Dep dep; char8_t c[K]; };\n",
        encoding="utf-8",
    )
    command = "clang++ -I../inc -DN=2 -DK=1 -DGONE -UGONE -std=c++20 -c ../src/game.cpp"
    entries = [{"directory": "out", "file": "../src/game.cpp", "command": command}]
    (work / "cc.json").write_text(json.dumps(entries), encoding="utf-8")
    argv = ["cpp", "src/game.h", "--target", "msvc-x64", "--root", "Game"]
    result = run_cli([*argv, "--compile-commands", "cc.json"], cwd=work)
    assert result.code == 0, result.stderr
    assert "--root Game --compile-commands cc.json\n" in result.stdout
    assert "doc: Dep, inc/dep.h:1\n" in result.stdout
    assert (
        "note[compile-commands]: include folders and macros come from the compilation "
        "database entry for src/game.cpp"
    ) in result.stderr
    # The options given are applied after the database's.
    given = run_cli([*argv, "--compile-commands", "cc.json", "-D", "N=5", "-D", "GONE=1"], cwd=work)
    assert given.code == 2 and "src/game.h:3:2: error[parse]: GONE" in given.stderr
    given = run_cli([*argv, "--compile-commands", "cc.json", "-DN=5", "--std", "c++17"], cwd=work)
    assert given.code == 2 and "char8_t" in given.stderr
    assert "--root Game -D N=5 --std c++17 --compile-commands cc.json" not in given.stdout
    given = run_cli([*argv, "--compile-commands", "cc.json", "-DN=5", "--std", "c++23"], cwd=work)
    assert given.code == 0, given.stderr
    assert "repeat-expr: 5\n" in given.stdout
    assert "--root Game -D N=5 --std c++23 --compile-commands cc.json\n" in given.stdout
    # The harness writes the database's macros, so the compiler sees the same headers.
    harness = run_cli(
        ["harness", *argv[1:], "--compile-commands", "cc.json", "-o", "checks.cpp"], cwd=work
    )
    assert harness.code == 0, harness.stderr
    text = (work / "checks.cpp").read_text(encoding="utf-8")
    assert "#define N 2\n#define K 1\n#undef GONE\n" in text


def test_std_in_the_regenerate_line(run_cli: Run, work: Path) -> None:
    argv = ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple"]
    assert "--std" not in run_cli([*argv, "--std", "c++17"], cwd=work).stdout
    assert "--root Simple --std c++20\n" in run_cli([*argv, "--std", "c++20"], cwd=work).stdout
    missing = run_cli([*argv, "--compile-commands", "none.json"], cwd=work)
    assert missing.code == 2 and "none.json: error[data-file]: cannot read" in missing.stderr


def test_big_endian_with_bitfields_warns(run_cli: Run, work: Path) -> None:
    (work / "bits.h").write_text(
        "struct Bits { unsigned a : 3; unsigned b : 5; };\nstruct Whole { unsigned a; };\n",
        encoding="utf-8",
    )
    argv = ["cpp", "bits.h", "--target", "msvc-x64", "--endian", "be"]
    bits = run_cli([*argv, "--root", "Bits"], cwd=work)
    assert bits.code == 0 and "warning[endian-bits]" in bits.stderr
    assert "  endian: be\n" in bits.stdout and "type: b3le" in bits.stdout
    whole = run_cli([*argv, "--root", "Whole"], cwd=work)
    assert "endian-bits" not in whole.stderr
    strict = run_cli([*argv, "--root", "Bits", "--strict"], cwd=work)
    assert strict.code == 1


def test_source_root(run_cli: Run, tmp_path: Path) -> None:
    project = tmp_path / "project"
    (project / "include").mkdir(parents=True)
    (project / "include" / "simple.h").write_text(SIMPLE, encoding="utf-8")
    argv = ["cpp", "include/simple.h", "--target", "msvc-x64", "--root", "Simple"]
    from_project = run_cli(argv, cwd=project).stdout
    other = run_cli(
        [
            "cpp",
            "project/include/simple.h",
            "--target",
            "msvc-x64",
            "--root",
            "Simple",
            "--source-root",
            "project",
        ],
        cwd=tmp_path,
    ).stdout
    assert "doc: include/simple.h:2" in from_project
    assert from_project == other


def test_includes_and_defines(run_cli: Run, tmp_path: Path) -> None:
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "dep.h").write_text("struct Dep { short s; };\n", encoding="utf-8")
    (tmp_path / "main.h").write_text(
        "#include <dep.h>\nstruct Main { Dep d; COUNT_T n; };\n", encoding="utf-8"
    )
    argv = [
        "cpp",
        "main.h",
        "--target",
        "msvc-x64",
        "--root",
        "Main",
        "-I",
        "inc",
        "-D",
        "COUNT_T=long long",
    ]
    result = run_cli(argv, cwd=tmp_path)
    assert result.code == 0, result.stderr
    assert "type: s8" in result.stdout
    assert "-I inc -D 'COUNT_T=long long'" in result.stdout
    assert run_cli([*argv, "-U", "COUNT_T"], cwd=tmp_path).code == 2


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["cpp", "simple.h", "--root", "Simple"], 3),  # --target is required
        (["cpp", "simple.h", "--target", "msvc-x64"], 3),  # --root is required
        (["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--std", "x"], 3),
        (["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--timeout", "0"], 3),
        (["cpp", "-", "-", "--target", "msvc-x64", "--root", "Simple"], 3),
        (["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--bogus"], 3),
        (["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple", "--stl", "stlport"], 3),
        (["cpp", "simple.h", "--target", "nope", "--root", "Simple"], 2),
        (["cpp", "simple.h", "--target", "msvc-x64", "--root", "Nope"], 2),
        (["cpp", "missing.h", "--target", "msvc-x64", "--root", "Simple"], 2),
        (
            [
                "cpp",
                "simple.h",
                "--target",
                "msvc-x64",
                "--root",
                "Simple",
                "--libclang",
                "no/such/libclang.dll",
            ],
            4,
        ),
    ],
)
def test_exit_codes(run_cli: Run, work: Path, argv: list[str], code: int) -> None:
    result = run_cli(argv, cwd=work, stdin="")
    assert result.code == code, result.stderr


@pytest.mark.parametrize("command", [[], ["cpp"], ["harness"], ["compare-draft"], ["targets"]])
def test_help(run_cli: Run, work: Path, command: list[str]) -> None:
    result = run_cli([*command, "--help"], cwd=work)
    assert result.code == 0 and result.stderr == ""
    assert " ".join(["usage: ksygen", *command]) in result.stdout


def test_parse_errors_are_reported_with_locations(run_cli: Run, work: Path) -> None:
    (work / "broken.h").write_text("struct Broken { int a } ;\n", encoding="utf-8")
    result = run_cli(["cpp", "broken.h", "--target", "msvc-x64", "--root", "Broken"], cwd=work)
    assert result.code == 2
    assert "broken.h:1:" in result.stderr and "error[parse]" in result.stderr
    assert result.stdout == ""


def test_missing_include(run_cli: Run, work: Path) -> None:
    (work / "inc.h").write_text("#include <nothere.h>\nstruct A { int a; };\n", encoding="utf-8")
    result = run_cli(["cpp", "inc.h", "--target", "msvc-x64", "--root", "A"], cwd=work)
    assert result.code == 2
    assert "inc.h:1:10: error[missing-include]" in result.stderr


def test_ambiguous_root(run_cli: Run, work: Path) -> None:
    (work / "amb.h").write_text(
        "namespace a { struct S { int x; }; }\nnamespace b { struct S { int y; }; }\n",
        encoding="utf-8",
    )
    result = run_cli(["cpp", "amb.h", "--target", "msvc-x64", "--root", "S"], cwd=work)
    assert result.code == 2 and "ambiguous" in result.stderr
    result = run_cli(["cpp", "amb.h", "--target", "msvc-x64", "--root", "b::S"], cwd=work)
    assert result.code == 0 and "- id: y" in result.stdout


def test_incomplete_root(run_cli: Run, work: Path) -> None:
    (work / "fwd.h").write_text("struct Fwd;\nstruct Other { int a; };\n", encoding="utf-8")
    result = run_cli(["cpp", "fwd.h", "--target", "msvc-x64", "--root", "Fwd"], cwd=work)
    assert result.code == 2
    assert "error[root-not-found]" in result.stderr or "error[incomplete-type]" in result.stderr


def test_types_option_adds_unreached_types(run_cli: Run) -> None:
    work = FIXTURES / "bitfield-mixed-types"
    result = run_cli(
        ["cpp", "bitfields.h", "--target", "x64-sysv", "--root", "F", "--types", "Flags"], cwd=work
    )
    assert result.code == 0
    assert "\n  flags:\n" in result.stdout


def test_user_target_file(run_cli: Run, work: Path) -> None:
    shutil.copy(
        Path(__file__).parents[2] / "src/ksygen/data/targets/x64-sysv.yaml", work / "mine.yaml"
    )
    text = (work / "mine.yaml").read_text(encoding="utf-8").replace("name: x64-sysv", "name: mine")
    (work / "mine.yaml").write_text(text, encoding="utf-8")
    result = run_cli(["cpp", "simple.h", "--target", "mine.yaml", "--root", "Simple"], cwd=work)
    assert result.code == 0
    assert "(target mine)" in result.stdout
    assert "--target mine.yaml" in result.stdout


def test_harness(run_cli: Run, work: Path) -> None:
    argv = ["harness", "simple.h", "--target", "msvc-x64", "--root", "Simple", "-D", "X=2"]
    result = run_cli([*argv, "-o", "checks.cpp", "--bit-samples", "samples"], cwd=work)
    assert result.code == 0, result.stderr
    checks = (work / "checks.cpp").read_text(encoding="utf-8")
    assert checks.startswith("// Generated by ksygen ")
    assert "// Regenerate: ksygen harness simple.h --target msvc-x64 --root Simple -D X=2" in checks
    assert "#define X 2\n" in checks and '#include "simple.h"\n' in checks
    assert "static_assert(offsetof(Simple, m_count) == 0" in checks
    assert "static_assert(sizeof(Simple) == 16" in checks
    assert (work / "samples" / "samples.cpp").is_file()
    expected = json.loads((work / "samples" / "samples.json").read_text(encoding="utf-8"))
    assert expected["samples"][0]["type"] == "Simple"
    check = [*argv, "-o", "checks.cpp", "--bit-samples", "samples", "--check"]
    assert run_cli(check, cwd=work).code == 0
    (work / "samples" / "samples.json").write_text("{}", encoding="utf-8")
    result = run_cli(check, cwd=work)
    assert result.code == 1
    assert result.stderr.count("note[check]") == 1  # only the file that differs
    assert "samples.json differs" in result.stderr


def test_harness_for_c_and_stdin(run_cli: Run, work: Path) -> None:
    (work / "point.h").write_text("struct Point { int x, y; };\n", encoding="utf-8")
    argv = ["harness", "point.h", "--target", "x64-sysv", "--root", "Point", "--std", "c11"]
    out = run_cli(argv, cwd=work).stdout
    assert "#include <stddef.h>" in out
    assert "_Static_assert(offsetof(struct Point, y) == 4" in out
    stdin = ["harness", "-", "--target", "x64-sysv", "--root", "Simple"]
    assert run_cli(stdin, cwd=work, stdin=SIMPLE).code == 3


CPP = ["cpp", "simple.h", "--target", "msvc-x64", "--root", "Simple"]


def test_cpp_compare_draft(run_cli: Run, work: Path) -> None:
    (work / "out").mkdir()
    before = (work / "simple.h").read_bytes()
    result = run_cli(["cpp", "--compare-draft", *CPP[1:], "-o", "out/simple.ksy"], cwd=work)
    assert result.code == 0, result.stderr
    assert (work / "simple.h").read_bytes() == before  # never taken for the draft's file
    draft = (work / "out" / "simple.compare.yaml").read_text(encoding="utf-8")
    assert draft.startswith(f"# Draft comparison settings by ksygen {__version__} for simple.ksy.")
    assert "  - $.next  # a pointer\n" in draft
    ksy = (work / "out" / "simple.ksy").read_text(encoding="utf-8")
    assert "compare" not in ksy and "tolerance" not in ksy  # the template does not change

    argv = [*CPP, "-o", "out/simple.ksy", "--compare-draft=d.yaml", "--tolerance", "1e-3"]
    assert run_cli(argv, cwd=work).code == 0
    assert (work / "d.yaml").is_file()
    assert run_cli([*argv, "--check"], cwd=work).code == 0
    (work / "d.yaml").unlink()
    assert run_cli([*argv, "--check"], cwd=work).code == 1
    assert not (work / "d.yaml").exists()


@pytest.mark.parametrize(
    "extra",
    [["--compare-draft"], ["-o", "s.ksy", "--tolerance", "1"], ["--compare-draft=d.yaml"]]
    + [["-o", "s.ksy", "--compare-draft=-", "--check"]]
    + [["-o", "s.ksy", "--compare-draft", "--tolerance", t] for t in ("-1", "inf", "1e999", "x")],
)
def test_cpp_compare_draft_usage(run_cli: Run, work: Path, extra: list[str]) -> None:
    result = run_cli([*CPP, *extra], cwd=work)
    if extra == ["--compare-draft=d.yaml"]:  # the template to stdout, the draft to a file
        assert result.code == 0 and (work / "d.yaml").is_file()
        assert "for simple.ksy." in (work / "d.yaml").read_text(encoding="utf-8")
        return
    assert result.code == 3, result.stderr
    assert not (work / "s.ksy").exists()


def test_compare_draft_command(run_cli: Run, work: Path) -> None:
    assert run_cli([*CPP, "-o", "simple.ksy"], cwd=work).code == 0
    result = run_cli(["compare-draft", "simple.ksy", "--tolerance", ".5"], cwd=work)
    assert result.code == 0, result.stderr
    assert result.stdout.startswith("# Draft comparison settings by ksygen ")
    assert "for simple.ksy." in result.stdout.splitlines()[0]
    assert "schema: arcanadiff-template-compare/1\n" in result.stdout
    assert "tolerance" not in result.stdout  # no float items

    text = (work / "simple.ksy").read_text(encoding="utf-8")
    piped = run_cli(["compare-draft", "-"], cwd=work, stdin=text)
    assert piped.code == 0 and "for <stdin>." in piped.stdout

    argv = ["compare-draft", "simple.ksy", "-o", "simple.compare.yaml"]
    assert run_cli(argv, cwd=work).code == 0
    assert run_cli([*argv, "--check"], cwd=work).code == 0
    assert run_cli([*argv, "--strict"], cwd=work).code == 0  # notes are not warnings
    (work / "simple.compare.yaml").write_text("changed\n", encoding="utf-8")
    assert run_cli([*argv, "--check"], cwd=work).code == 1
    for output in ([], ["-o", "-"]):  # nothing to compare with, and --check never writes
        unnamed = run_cli(["compare-draft", "simple.ksy", "--check", *output], cwd=work)
        assert unnamed.code == 3 and unnamed.stdout == ""

    missing = run_cli(["compare-draft", "none.ksy", "--diagnostics", "json"], cwd=work)
    assert missing.code == 2
    assert json.loads(missing.stderr.splitlines()[0])["code"] == "data-file"
    (work / "bad.ksy").write_text("seq:\n  - id: a\n    if: x\n", encoding="utf-8")
    noted = run_cli(["compare-draft", "bad.ksy"], cwd=work)
    assert noted.code == 0
    assert noted.stderr.startswith("bad.ksy:2: note[skipped]: a is not in the comparison draft")
    assert run_cli(["compare-draft"], cwd=work).code == 3
