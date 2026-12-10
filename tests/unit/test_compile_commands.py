from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ksygen.diagnostics import KsygenError
from ksygen.frontends.cpp import compile_commands
from ksygen.limits import DEFAULT_LIMITS, Limits


def write_db(folder: Path, entries: list[dict[str, object]]) -> Path:
    path = folder / "compile_commands.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def load(
    folder: Path, entries: list[dict[str, object]], header: str | None = "src/a.h"
) -> compile_commands.DatabaseArgs:
    path = write_db(folder, entries)
    first = None if header is None else folder / header
    return compile_commands.load(path, "cc.json", first, DEFAULT_LIMITS)


def entry(file: str, *args: str, directory: str = ".") -> dict[str, object]:
    return {"directory": directory, "file": file, "arguments": ["clang++", *args, "-c", file]}


def error(folder: Path, entries: object, header: str = "src/a.h") -> tuple[str, str]:
    path = folder / "compile_commands.json"
    path.write_text(entries if isinstance(entries, str) else json.dumps(entries), "utf-8")
    with pytest.raises(KsygenError) as info:
        compile_commands.load(path, "cc.json", folder / header, DEFAULT_LIMITS)
    d = info.value.diagnostics[0]
    assert d.file == "cc.json"
    return d.code, d.message


ENTRIES = [
    entry("other/x.cpp", "-DPICK=first"),
    entry("src/b.cpp", "-DPICK=folder"),
    entry("src/a.cpp", "-DPICK=stem"),
    entry("src/a.h", "-DPICK=header"),
]


@pytest.mark.parametrize(
    ("entries", "pick"),
    [
        (ENTRIES, "header"),
        (ENTRIES[:3], "stem"),
        (ENTRIES[:2], "folder"),
        (ENTRIES[:1], "first"),
    ],
    ids=["the header itself", "same stem", "same folder", "first entry"],
)
def test_entry_choice(tmp_path: Path, entries: list[dict[str, object]], pick: str) -> None:
    assert load(tmp_path, entries).defines == [f"PICK={pick}"]


def test_entry_choice_without_a_header_file(tmp_path: Path) -> None:
    assert load(tmp_path, ENTRIES, header=None).defines == ["PICK=first"]


def test_entry_paths_are_compared_as_files(tmp_path: Path) -> None:
    entries = [
        entry("x.cpp", "-DPICK=first"),
        entry("../src/./a.cpp", "-DPICK=stem", directory="b"),
    ]
    assert load(tmp_path, entries).defines == ["PICK=stem"]


def test_gcc_spellings(tmp_path: Path) -> None:
    taken = load(
        tmp_path,
        [
            entry(
                "src/a.cpp",
                "-Iinc",
                "-I",
                "inc2",
                "-isystem",
                "sys",
                "-isystemsys2",
                "-DA",
                "-D",
                "B=2",
                "-DF(x)=x",
                "-UC",
                "-U",
                "D",
                "-std=gnu++20",
                "/Inot-taken",
                "/DNOT_TAKEN",
                directory="build",
            )
        ],
    )
    build = tmp_path / "build"
    assert taken.includes == [os.path.normpath(build / "inc"), os.path.normpath(build / "inc2")]
    assert taken.system_includes == [os.path.normpath(build / n) for n in ("sys", "sys2")]
    assert taken.defines == ["A", "B=2", "F(x)=x"]
    assert taken.undefines == ["C", "D"]
    assert taken.std == "gnu++20"


def test_msvc_spellings(tmp_path: Path) -> None:
    args = ["cl.exe", "/I", "inc", "/Iinc2", "-Iinc3", "/DA", "/D", "B=2", "-DC", "/UD", "-UE"]
    entries: list[dict[str, object]] = [
        {"directory": ".", "file": "src/a.cpp", "arguments": [*args, "/std:c++latest", "-c"]},
    ]
    taken = load(tmp_path, entries)
    assert taken.includes == [os.path.normpath(tmp_path / n) for n in ("inc", "inc2", "inc3")]
    assert taken.defines == ["A", "B=2", "C"]
    assert taken.undefines == ["D", "E"]
    assert taken.std == "c++2c"


def test_other_flags_are_ignored(tmp_path: Path) -> None:
    taken = load(
        tmp_path,
        [
            entry(
                "src/a.cpp",
                "--target=i686-pc-windows-msvc",
                "-m32",
                "-Xclang",
                "-load",
                "-Xclang",
                "plugin.dll",
                "-fplugin=plugin.dll",
                "--config=x.cfg",
                "-include",
                "forced.h",
                "-iquote",
                "q",
                "-std=not-a-standard",
                "/FIforced.h",
            )
        ],
    )
    assert (taken.includes, taken.system_includes, taken.macros, taken.std) == ([], [], {}, None)


def test_the_last_macro_option_wins(tmp_path: Path) -> None:
    taken = load(tmp_path, [entry("src/a.cpp", "-DA=1", "-UA", "-UB", "-DB=2", "-DA=3")])
    assert taken.defines == ["B=2", "A=3"]
    assert taken.undefines == []


def test_command_form_with_posix_quoting(tmp_path: Path) -> None:
    command = "/usr/bin/clang++ -I'my inc' -D'MSG=\"hi there\"' -c src/a.cpp"
    taken = load(tmp_path, [{"directory": ".", "file": "src/a.cpp", "command": command}])
    assert taken.includes == [os.path.normpath(tmp_path / "my inc")]
    assert taken.defines == ['MSG="hi there"']


def test_command_form_with_windows_quoting(tmp_path: Path) -> None:
    command = r'"..\VC Tools\cl.exe" /I"my inc" /I sub\dir "/DMSG=\"hi\"" /c src\a.cpp'
    taken = load(tmp_path, [{"directory": ".", "file": "src/a.cpp", "command": command}])
    assert taken.includes == [os.path.normpath(tmp_path / n) for n in ("my inc", r"sub\dir")]
    assert taken.defines == ['MSG="hi"']


def test_windows_splitting() -> None:
    split = compile_commands.split_command
    assert split(r'a\\\"b "c d" e""f "g""h" \\', msvc=True) == ['a\\"b', "c d", "ef", 'g"h', "\\\\"]
    assert split(r"a\b c", msvc=False) == ["ab", "c"]


def test_response_files(tmp_path: Path) -> None:
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "a.rsp").write_text('/I inc\n"/DMSG=\\"x y\\"" @b.rsp\n', "utf-8")
    (tmp_path / "build" / "b.rsp").write_bytes("/DFROM_UTF16\r\n".encode("utf-16"))
    args = ["cl", "@a.rsp", "/c", "src/a.cpp"]
    entries: list[dict[str, object]] = [
        {"directory": "build", "file": "../src/a.cpp", "arguments": args}
    ]
    taken = load(tmp_path, entries)
    assert taken.includes == [os.path.normpath(tmp_path / "build" / "inc")]
    assert taken.defines == ['MSG="x y"', "FROM_UTF16"]


@pytest.mark.parametrize(
    ("entries", "code", "message"),
    [
        ("[{", "data-file", "not valid JSON"),
        ("[" * 100_000, "data-file", "not valid JSON"),
        ('{"directory": "."}', "data-file", "not a non-empty JSON array"),
        ("[]", "data-file", "not a non-empty JSON array"),
        ("[1]", "data-file", "entry 0 is not an object"),
        ('[{"file": "a.cpp", "command": "cc"}]', "data-file", "'directory' and 'file'"),
        ('[{"directory": ".", "file": "a.cpp"}]', "data-file", "'command' or 'arguments'"),
        ('[{"directory": ".", "file": "a.cpp", "arguments": [1]}]', "data-file", "not text"),
        ('[{"directory": ".", "file": "a.cpp", "arguments": []}]', "data-file", "is empty"),
        (
            '[{"directory": ".", "file": "a.cpp", "command": "cc \'-DA"}]',
            "data-file",
            "cannot split the command of entry 0",
        ),
        ([entry("a.cpp", "-DA=1\n#include <x>")], "data-file", "not a valid -D value"),
        ([entry("a.cpp", "-DA B")], "data-file", "not a valid -D value"),
        ([entry("a.cpp", "-U", "A=1")], "data-file", "is not a macro name"),
        ([entry("a.cpp", "@missing.rsp")], "data-file", "cannot read the response file"),
        ([entry("a.cpp", "@self.rsp")], "limit", "nested deeper than 8"),
    ],
)
def test_database_errors(tmp_path: Path, entries: object, code: str, message: str) -> None:
    (tmp_path / "self.rsp").write_text("-DA @self.rsp", encoding="utf-8")
    got_code, got = error(tmp_path, entries)
    assert got_code == code
    assert message in got


def test_size_limit_counts_the_response_files(tmp_path: Path) -> None:
    (tmp_path / "big.rsp").write_text("-DA " * 300, encoding="utf-8")
    path = write_db(tmp_path, [entry("a.cpp", "@big.rsp")])
    limits = Limits(compile_commands_bytes=path.stat().st_size + 1000)
    with pytest.raises(KsygenError) as info:
        compile_commands.load(path, "cc.json", None, limits)
    assert info.value.diagnostics[0].code == "limit"
    limits = Limits(compile_commands_bytes=path.stat().st_size + 1200)
    assert compile_commands.load(path, "cc.json", None, limits).defines == ["A"]


def test_oversized_database(tmp_path: Path) -> None:
    path = write_db(tmp_path, [entry("a.cpp", "-DA")])
    with pytest.raises(KsygenError) as info:
        compile_commands.load(path, "cc.json", None, Limits(compile_commands_bytes=10))
    assert info.value.diagnostics[0].code == "limit"
