"""Hostile inputs: each ends in exit code 2 with the expected diagnostic code, within the time
limit, writes nothing, and does not use memory in proportion to the counts in the input.

The inputs are generated into a temporary folder, so that large ones are not kept in the
repository."""

from __future__ import annotations

import json
import sys
import time
import tracemalloc
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ksygen.frontends import cpp
from tests.conftest import CliResult

Run = Callable[..., CliResult]

SECONDS = 30.0
"""Every case must end well within the default parse time limit (60 s)."""
MIB = 1024 * 1024


def error_codes(result: CliResult) -> list[str]:
    codes = []
    for line in result.stderr.splitlines():
        obj = json.loads(line)
        if obj.get("severity") == "error":
            codes.append(obj["code"])
    return codes


def timed(run_cli: Run, argv: list[str], cwd: Path) -> tuple[CliResult, float]:
    start = time.monotonic()
    result = run_cli([*argv, "--diagnostics", "json"], cwd=cwd)
    return result, time.monotonic() - start


def peak_memory(run_cli: Run, argv: list[str], cwd: Path) -> int:
    """The most memory of a run. Tracing makes it many times slower, so never time this run."""
    tracemalloc.start()
    try:
        run_cli(argv, cwd=cwd)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@dataclass(frozen=True)
class Case:
    header: str
    code: str
    root: str = "Root"
    args: tuple[str, ...] = ()
    files: dict[str, str] = field(default_factory=dict)


def _doubling_macros(last: str) -> str:
    lines = ["#define A0 ;"] + [f"#define A{i} A{i - 1} A{i - 1}" for i in range(1, 48)]
    return "\n".join(lines) + f"\n{last}\nstruct Root {{ int a; }};\n"


def _chain(depth: int) -> str:
    text = f"struct N{depth} {{ int x; }};\n"
    return text + "".join(f"struct N{i} {{ N{i + 1} n; }};\n" for i in range(depth - 1, -1, -1))


def _many_records() -> str:
    leaves = "".join(f"struct L{i} {{ int v; }};\n" for i in range(10_001))
    groups = "".join(
        "struct G{} {{ {} }};\n".format(
            g, " ".join(f"L{g * 100 + j} m{j};" for j in range(100) if g * 100 + j < 10_001)
        )
        for g in range(101)
    )
    root = "struct Root { " + " ".join(f"G{g} g{g};" for g in range(101)) + " };\n"
    return leaves + groups + root


RECURSIVE_TEMPLATE = (
    "template <int N> struct R { R<N - 1> r; int x; };\ntemplate <> struct R<0> { int x; };\n"
)

CASES = {
    "syntax-error": Case("struct Root { int a; \n", "parse"),
    "binary-garbage": Case("\x00\x01\x7f junk }}}} ;;; struct Root { int a; };\n", "parse"),
    "endless-macro-expansion": Case(
        _doubling_macros("A47"), "parse-timeout", args=("--timeout", "2")
    ),
    "include-cycle": Case(
        '#include "cycle.h"\nstruct Root { int a; };\n',
        "parse",
        files={"cycle.h": '#include "cycle.h"\n'},
    ),
    "bracket-nesting": Case(
        "".join(f"namespace n{i} {{ " for i in range(300)) + "struct Root { int a; };" + "}" * 300,
        "parse",
    ),
    "template-recursion": Case(RECURSIVE_TEMPLATE + "struct Root { R<5000> r; };\n", "parse"),
    "huge-array": Case("struct Root { char a[1ull << 40]; };\n", "limit"),
    "huge-array-product": Case("struct Root { char a[1 << 20][1 << 20]; };\n", "limit"),
    "deep-nesting": Case(_chain(70), "limit", root="N0"),
    "deep-template-nesting": Case(RECURSIVE_TEMPLATE + "struct Root { R<100> r; };\n", "limit"),
    "deep-unnamed-nesting": Case(
        "struct Root { " + "struct { " * 100 + "int x;" + " } m;" * 100 + " };\n", "limit"
    ),
    "many-records": Case(_many_records(), "limit"),
    "many-fields": Case(
        "struct Root { " + " ".join(f"int f{i};" for i in range(10_001)) + " };\n", "limit"
    ),
    "huge-enum": Case(
        "enum E { " + ", ".join(f"E{i}" for i in range(65_537)) + " };\nstruct Root { E e; };\n",
        "limit",
    ),
    "many-stubbed-includes": Case(
        "".join(f'#include "missing/m{i}.h"\n' for i in range(257)) + "struct Root { int a; };\n",
        "limit",
        args=("--stub-missing-includes",),
    ),
}


@pytest.mark.parametrize("name", list(CASES))
def test_hostile_header(run_cli: Run, tmp_path: Path, name: str) -> None:
    case = CASES[name]
    (tmp_path / "h.h").write_text(case.header, encoding="utf-8")
    for file_name, text in case.files.items():
        (tmp_path / file_name).write_text(text, encoding="utf-8")
    argv = ["cpp", "h.h", "--target", "msvc-x64", "--root", case.root, "-o", "out.ksy"]
    result, seconds = timed(run_cli, [*argv, *case.args], tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result)[0] == case.code, result.stderr
    assert seconds < SECONDS
    assert not (tmp_path / "out.ksy").exists()


def _db(*args: str) -> str:
    return json.dumps([{"directory": ".", "file": "h.cpp", "arguments": ["clang++", *args]}])


DATABASES = {
    "malformed": ("[{", {}, "data-file"),
    "deep": ("[" * 100_000, {}, "data-file"),
    "not-utf8": ("[\udcff]", {}, "data-file"),
    "define-with-a-newline": (_db("-DA=1\n#include <other.h>"), {}, "data-file"),
    "response-file-cycle": (_db("@a.rsp"), {"a.rsp": "@b.rsp"}, "limit"),
    "missing-response-file": (_db("@nope.rsp"), {}, "data-file"),
}
DATABASES["response-file-cycle"][1]["b.rsp"] = "@a.rsp"


@pytest.mark.parametrize("name", list(DATABASES))
def test_hostile_compilation_database(run_cli: Run, tmp_path: Path, name: str) -> None:
    text, files, code = DATABASES[name]
    (tmp_path / "cc.json").write_bytes(text.encode("utf-8", "surrogateescape"))
    for file_name, content in files.items():
        (tmp_path / file_name).write_text(content, encoding="utf-8")
    (tmp_path / "h.h").write_text("struct Root { int a; };\n", encoding="utf-8")
    argv = ["cpp", "h.h", "--target", "msvc-x64", "--root", "Root", "-o", "out.ksy"]
    result, seconds = timed(run_cli, [*argv, "--compile-commands", "cc.json"], tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result) == [code]
    assert seconds < SECONDS
    assert not (tmp_path / "out.ksy").exists()


@pytest.mark.parametrize("big", ["cc.json", "big.rsp"])
def test_oversized_compilation_database(run_cli: Run, tmp_path: Path, big: str) -> None:
    (tmp_path / "cc.json").write_text(_db("@big.rsp"), encoding="utf-8")
    with (tmp_path / big).open("ab") as file:
        file.truncate(64 * MIB + 1)  # sparse where the file system allows it; never read
    (tmp_path / "h.h").write_text("struct Root { int a; };\n", encoding="utf-8")
    argv = ["cpp", "h.h", "--target", "msvc-x64", "--root", "Root", "-o", "out.ksy"]
    result, seconds = timed(run_cli, [*argv, "--compile-commands", "cc.json"], tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result) == ["limit"]
    assert seconds < SECONDS


def test_compilation_database_flags_that_are_not_taken(run_cli: Run, tmp_path: Path) -> None:
    """Flags that would load code, read other files, or change the target are ignored."""
    database = _db(
        "-Xclang",
        "-load",
        "-Xclang",
        "./plugin.dll",
        "-fplugin=./plugin.dll",
        "--config=./other.cfg",
        "-include",
        "missing.h",
        "--target=i686-pc-linux-gnu",
        "-m32",
        "-DWIDE=1",
    )
    (tmp_path / "cc.json").write_text(database, encoding="utf-8")
    (tmp_path / "h.h").write_text(
        "struct Root { long a; void *p; char w[WIDE]; };\n", encoding="utf-8"
    )
    argv = ["cpp", "h.h", "--target", "msvc-x64", "--root", "Root", "--compile-commands", "cc.json"]
    result = run_cli(argv, cwd=tmp_path)
    assert result.code == 0, result.stderr
    assert "    type: s4\n" in result.stdout  # long on msvc-x64
    assert "    size: 8\n" in result.stdout or "    type: u8\n" in result.stdout  # a 64-bit pointer


def _fan(levels: int) -> str:
    """Each level holds two of the level below: few records, 2**levels members in a sample."""
    text = "struct F0 { char c; };\n"
    text += "".join(f"struct F{i} {{ F{i - 1} a; F{i - 1} b; }};\n" for i in range(1, levels + 1))
    return text + f"struct Root {{ F{levels} f; }};\n"


HARNESS = ["harness", "h.h", "--target", "msvc-x64", "--root", "Root", "-o", "checks.cpp"]


def test_bit_sample_bytes_are_limited(run_cli: Run, tmp_path: Path) -> None:
    """The size is checked before the object image is made."""
    (tmp_path / "h.h").write_text("struct Root { char a[1 << 30]; };\n", encoding="utf-8")
    argv = [*HARNESS, "--bit-samples", "samples"]
    result, seconds = timed(run_cli, argv, tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result) == ["limit"]
    assert "bytes" in result.stderr
    assert seconds < SECONDS
    assert peak_memory(run_cli, argv, tmp_path) < 16 * MIB
    assert not (tmp_path / "checks.cpp").exists()
    assert not (tmp_path / "samples").exists()


def test_bit_sample_members_are_limited(run_cli: Run, tmp_path: Path) -> None:
    """Few records, but 2**21 members in the root's sample. The values made before the limit
    are bounded by the limit, not by the input (tracemalloc would make this case slow)."""
    (tmp_path / "h.h").write_text(_fan(21), encoding="utf-8")
    result, seconds = timed(run_cli, [*HARNESS, "--bit-samples", "samples"], tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result) == ["limit"]
    assert "members" in result.stderr
    assert seconds < SECONDS
    assert not (tmp_path / "checks.cpp").exists()
    assert not (tmp_path / "samples").exists()


def test_large_counts_use_no_memory_in_proportion(run_cli: Run, tmp_path: Path) -> None:
    header = "struct Big { char a[2147483647]; };\nstruct Root { Big b[1000]; int n; };\n"
    (tmp_path / "h.h").write_text(header, encoding="utf-8")
    argv = ["cpp", "h.h", "--target", "msvc-x64", "--root", "Root"]
    result = run_cli(argv, cwd=tmp_path)
    assert result.code == 0, result.stderr
    assert "repeat-expr: 1000" in result.stdout
    assert peak_memory(run_cli, argv, tmp_path) < 64 * MIB


TARGET = """\
schema: ksygen-target/1
name: my-target
triple: x86_64-unknown-linux-gnu
"""


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (
            TARGET
            + "x: &a [1, 1, 1, 1, 1, 1, 1, 1]\n"
            + "".join(f"y{i}: &a{i} [*a, *a, *a, *a, *a, *a, *a, *a]\n" for i in range(9)),
            "data-file",
        ),
        (TARGET + "x: " + "[" * 100 + "]" * 100 + "\n", "limit"),
        (TARGET + "#" * (1024 * 1024 + 1) + "\n", "limit"),
        (TARGET + "x: \udcff\n", "data-file"),
    ],
    ids=["aliases", "deep", "oversized", "not-utf8"],
)
def test_hostile_target_file(run_cli: Run, tmp_path: Path, text: str, code: str) -> None:
    (tmp_path / "t.yaml").write_bytes(text.encode("utf-8", "surrogateescape"))
    (tmp_path / "h.h").write_text("struct Root { int a; };\n", encoding="utf-8")
    argv = ["cpp", "h.h", "--target", "./t.yaml", "--root", "Root", "-o", "out.ksy"]
    result, seconds = timed(run_cli, argv, tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result) == [code]
    assert seconds < SECONDS
    assert not (tmp_path / "out.ksy").exists()


@pytest.mark.parametrize(
    ("script", "code"),
    [
        ("import time; time.sleep(30)", "parse-timeout"),
        ("import os; os.abort()", "parser-crash"),
        ("import sys; sys.stdin.read(); sys.stdout.write('[' * 100000)", "parser-crash"),
    ],
    ids=["hangs", "crashes", "bad-output"],
)
def test_failing_worker(
    run_cli: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str, code: str
) -> None:
    monkeypatch.setattr(cpp, "_worker_command", lambda: [sys.executable, "-c", script])
    (tmp_path / "h.h").write_text("struct Root { int a; };\n", encoding="utf-8")
    argv = ["cpp", "h.h", "--target", "msvc-x64", "--root", "Root", "--timeout", "2"]
    result, seconds = timed(run_cli, argv, tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result) == [code]
    assert seconds < SECONDS


KSY = "meta:\n  id: t\nseq:\n  - id: a\n    type: u4\n"


def _ksy_diamond(levels: int) -> str:
    """Each type holds two of the next: 2**levels paths to the last one."""
    lines = ["meta:", "  id: t", "seq:", "  - id: top", "    type: t0", "types:"]
    for i in range(levels):
        lines += [f"  t{i}:", "    seq:", "      - id: x", f"        type: t{i + 1}"]
        lines += ["      - id: y", f"        type: t{i + 1}"]
    lines += [f"  t{levels}:", "    seq:", "      - id: saved_at", "        type: u8"]
    return "\n".join(lines) + "\n"


def _ksy_chain(count: int) -> str:
    """A type chain far deeper than any path is written."""
    lines = ["meta:", "  id: t", "seq:", "  - id: top", "    type: t0", "types:"]
    for i in range(count):
        lines += [f"  t{i}:", "    seq:", f"      - id: crc_{i}", "        type: u4"]
        lines += ["      - id: next", f"        type: t{i + 1}"]
    lines += [f"  t{count}:", "    seq:", "      - id: last", "        type: u1"]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (
            KSY + "x: &a [1, 1, 1, 1]\n" + "".join(f"y{i}: &a{i} [*a, *a]\n" for i in range(9)),
            "parse",
        ),
        (KSY + "x: " + "[" * 100 + "]" * 100 + "\n", "limit"),
        (KSY + "#" * (1024 * 1024 + 1) + "\n", "limit"),
        ("- just\n- a list\n", "parse"),
        ("seq: {id: a}\n", "parse"),
        ("seq: [\n", "parse"),
    ],
    ids=["aliases", "deep", "oversized", "not-a-mapping", "seq-not-a-list", "not-yaml"],
)
def test_hostile_ksy(run_cli: Run, tmp_path: Path, text: str, code: str) -> None:
    (tmp_path / "t.ksy").write_text(text, encoding="utf-8")
    result, seconds = timed(run_cli, ["compare-draft", "t.ksy", "-o", "t.compare.yaml"], tmp_path)
    assert result.code == 2, result.stderr
    assert error_codes(result) == [code]
    assert seconds < SECONDS
    assert not (tmp_path / "t.compare.yaml").exists()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (_ksy_diamond(60), "'**.saved_at'"),
        (_ksy_chain(5000), "'**.crc_4999'"),
        (
            "seq:\n  - id: a\n    type: a\ntypes:\n  a:\n    seq:\n      - id: b\n"
            "        type: a\n        repeat: eos\n      - id: key\n        type: u4\n",
            "'**.b[*]'",
        ),
    ],
    ids=["paths-without-end", "deep-chain", "type-cycle"],
)
def test_hostile_ksy_graphs_end_in_patterns(
    run_cli: Run, tmp_path: Path, text: str, expected: str
) -> None:
    (tmp_path / "t.ksy").write_text(text, encoding="utf-8")
    argv = ["compare-draft", "t.ksy"]
    result, seconds = timed(run_cli, argv, tmp_path)
    assert result.code == 0, result.stderr
    assert expected in result.stdout
    assert seconds < SECONDS
    assert peak_memory(run_cli, argv, tmp_path) < 256 * MIB
