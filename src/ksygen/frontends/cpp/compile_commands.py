"""Reading a compilation database (``compile_commands.json``): the include folders, macros, and
language standard of one entry. Every other flag, including target and architecture flags, is
ignored: ``--target`` decides the target."""

from __future__ import annotations

import json
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from ksygen.datafiles import decode_utf8, read_limited
from ksygen.diagnostics import fail
from ksygen.frontends.cpp.args import valid_std
from ksygen.limits import Limits

KIND = "compilation database"
_MSVC_DRIVERS = frozenset({"cl", "clang-cl"})
_MAX_RESPONSE_DEPTH = 8
# The value of /std:c++latest for clang.
_MSVC_STD = {"c++latest": "c++2c"}
# A macro as -D takes it: a name, optional parameters, and an optional value on one line.
_DEFINE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\([A-Za-z0-9_, .]*\))?(=[^\x00-\x1f\x7f]*)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(slots=True)
class DatabaseArgs:
    """What ksygen takes from the chosen entry. Paths are absolute. Each macro name is in
    ``defines`` or ``undefines``, not both: the last -D or -U for it decides."""

    file: str
    includes: list[str] = field(default_factory=list)
    system_includes: list[str] = field(default_factory=list)
    macros: dict[str, str | None] = field(default_factory=dict)
    std: str | None = None

    @property
    def defines(self) -> list[str]:
        return [value for value in self.macros.values() if value is not None]

    @property
    def undefines(self) -> list[str]:
        return [name for name, value in self.macros.items() if value is None]


@dataclass(frozen=True, slots=True)
class _Entry:
    index: int
    directory: Path
    file: Path
    command: str | None
    arguments: list[str] | None


def load(path: Path, label: str, first_header: Path | None, limits: Limits) -> DatabaseArgs:
    """Read the database and take the arguments of the entry for ``first_header``."""
    text = read_limited(path, limits.compile_commands_bytes, label, KIND)
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise fail("data-file", f"{KIND} is not valid JSON: {exc}", file=label) from exc
    entries = _entries(data, label, Path(os.path.abspath(path)).parent)
    entry = choose(entries, first_header)
    budget = _Budget(limits.compile_commands_bytes - len(text.encode("utf-8")))
    if entry.arguments is not None:
        argv = list(entry.arguments)
        msvc = _is_msvc(argv[0]) if argv else False
    else:
        assert entry.command is not None
        msvc = _is_msvc(_first_word(entry.command))
        argv = _split(entry.command, msvc, label, f"the command of entry {entry.index}")
    argv = _expand_response_files(argv, entry.directory, msvc, label, budget, depth=0)
    try:
        return take(argv[1:], entry.directory, str(entry.file), msvc=msvc)
    except ValueError as exc:
        raise fail("data-file", f"{KIND} entry {entry.index}: {exc}", file=label) from exc


def _entries(data: object, label: str, base: Path) -> list[_Entry]:
    if not isinstance(data, list) or not data:
        raise fail("data-file", f"{KIND} is not a non-empty JSON array", file=label)
    entries: list[_Entry] = []
    for index, item in enumerate(data):
        where = f"{KIND} entry {index}"
        if not isinstance(item, dict):
            raise fail("data-file", f"{where} is not an object", file=label)
        directory = item.get("directory")
        file = item.get("file")
        command = item.get("command")
        arguments = item.get("arguments")
        if not isinstance(directory, str) or not isinstance(file, str):
            raise fail("data-file", f"{where} needs 'directory' and 'file' strings", file=label)
        if arguments is not None:
            if not isinstance(arguments, list) or not all(isinstance(a, str) for a in arguments):
                raise fail("data-file", f"{where}: 'arguments' is not text", file=label)
            if not arguments:
                raise fail("data-file", f"{where}: 'arguments' is empty", file=label)
        elif not isinstance(command, str):
            raise fail("data-file", f"{where} needs 'command' or 'arguments'", file=label)
        folder = base / directory
        entries.append(
            _Entry(
                index,
                folder,
                folder / file,
                command if arguments is None else None,
                arguments,
            )
        )
    return entries


def choose(entries: list[_Entry], header: Path | None) -> _Entry:
    """The entry for the header itself; else a source file in its folder with the same stem;
    else any source file in its folder; else the first entry."""
    if header is not None:
        key = _key(header)
        folder = _key(header.parent)
        stem = os.path.normcase(header.stem)
        for test in (
            lambda e: _key(e.file) == key,
            lambda e: _key(e.file.parent) == folder and os.path.normcase(e.file.stem) == stem,
            lambda e: _key(e.file.parent) == folder,
        ):
            for entry in entries:
                if test(entry):
                    return entry
    return entries[0]


def _key(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _is_msvc(driver: str) -> bool:
    name = driver.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name.removesuffix(".exe") in _MSVC_DRIVERS


def _first_word(command: str) -> str:
    text = command.lstrip()
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 0 else text[1:]
    return text.split(None, 1)[0] if text else ""


def split_command(command: str, *, msvc: bool) -> list[str]:
    """Split a command line: with the Windows rules for an MSVC-style driver (backslashes are
    path separators), with the POSIX shell rules otherwise. The rules follow the driver, not
    the machine, so the result is the same everywhere."""
    if not msvc:
        return shlex.split(command, posix=True)  # ValueError for an unclosed quote
    return _split_windows(command)


def _split(text: str, msvc: bool, label: str, what: str) -> list[str]:
    try:
        return split_command(text, msvc=msvc)
    except ValueError as exc:
        raise fail("data-file", f"{KIND}: cannot split {what}: {exc}", file=label) from exc


def _split_windows(command: str) -> list[str]:
    """The rules of ``CommandLineToArgvW``: 2n backslashes and a quote give n backslashes and
    toggle quoting; 2n+1 give n and a literal quote; ``""`` inside quotes is a literal quote."""
    args: list[str] = []
    current: list[str] = []
    in_arg = False
    quoted = False
    i = 0
    while i < len(command):
        ch = command[i]
        if ch in " \t\r\n" and not quoted:
            if in_arg:
                args.append("".join(current))
                current = []
                in_arg = False
            i += 1
            continue
        in_arg = True
        if ch == "\\":
            run = 0
            while i < len(command) and command[i] == "\\":
                run += 1
                i += 1
            if i < len(command) and command[i] == '"':
                current.append("\\" * (run // 2))
                if run % 2:
                    current.append('"')
                    i += 1
            else:
                current.append("\\" * run)
            continue
        if ch == '"':
            if quoted and i + 1 < len(command) and command[i + 1] == '"':
                current.append('"')
                i += 2
                continue
            quoted = not quoted
            i += 1
            continue
        current.append(ch)
        i += 1
    if in_arg:
        args.append("".join(current))
    return args


class _Budget:
    """The bytes of response files that may still be read (the database's own limit)."""

    def __init__(self, remaining: int) -> None:
        self.remaining = remaining


def _expand_response_files(
    argv: list[str], directory: Path, msvc: bool, label: str, budget: _Budget, *, depth: int
) -> list[str]:
    """Replace each ``@file`` argument with the arguments in that file."""
    out: list[str] = []
    for arg in argv:
        if not arg.startswith("@") or len(arg) == 1:
            out.append(arg)
            continue
        if depth >= _MAX_RESPONSE_DEPTH:
            raise fail(
                "limit",
                f"response files are nested deeper than {_MAX_RESPONSE_DEPTH}",
                file=label,
            )
        path = directory / arg[1:]
        try:
            data = path.read_bytes() if path.stat().st_size <= budget.remaining else None
        except OSError as exc:
            raise fail(
                "data-file",
                f"cannot read the response file {arg[1:]}: {exc.strerror or exc}",
                file=label,
            ) from exc
        if data is None or len(data) > budget.remaining:
            raise fail("limit", f"{KIND} and its response files are too large", file=label)
        budget.remaining -= len(data)
        text = _decode_response(data, label)
        inner = _split(text, msvc, label, f"the response file {arg[1:]}")
        out.extend(_expand_response_files(inner, directory, msvc, label, budget, depth=depth + 1))
    return out


def _decode_response(data: bytes, label: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise fail("data-file", "a response file is not valid UTF-16", file=label) from exc
    return decode_utf8(data, label, "response file")


def take(argv: list[str], directory: Path, file: str, *, msvc: bool) -> DatabaseArgs:
    """The include folders, macros, and standard in ``argv`` (without the driver)."""
    taken = DatabaseArgs(file=file)
    i = 0
    while i < len(argv):
        arg = argv[i]
        i += 1
        if msvc and arg.startswith("-"):
            arg = "/" + arg[1:]  # cl takes - and / alike
        for flag, kind in _FLAGS:
            if flag.startswith("/") != msvc:
                continue
            if not arg.startswith(flag):
                continue
            value = arg[len(flag) :]
            if not value and kind != "std":
                if i >= len(argv):
                    break
                value = argv[i]
                i += 1
            _add(taken, kind, value, directory)
            break
    return taken


_FLAGS = (
    ("-isystem", "system"),
    ("-I", "include"),
    ("-D", "define"),
    ("-U", "undefine"),
    ("-std=", "std"),
    ("/I", "include"),
    ("/D", "define"),
    ("/U", "undefine"),
    ("/std:", "std"),
)


def _add(taken: DatabaseArgs, kind: str, value: str, directory: Path) -> None:
    if kind in ("include", "system"):
        if not value:
            return
        path = os.path.normpath(os.path.join(directory, value))
        (taken.includes if kind == "include" else taken.system_includes).append(path)
    elif kind == "define":
        if not _DEFINE.fullmatch(value):
            raise ValueError(f"the macro {value[:80]!r} is not a valid -D value")
        name = re.split(r"[(=]", value, maxsplit=1)[0]
        taken.macros.pop(name, None)
        taken.macros[name] = value
    elif kind == "undefine":
        if not _NAME.fullmatch(value):
            raise ValueError(f"{value[:80]!r} is not a macro name")
        taken.macros.pop(value, None)
        taken.macros[value] = None
    else:
        std = _MSVC_STD.get(value, value)
        if valid_std(std):
            taken.std = std
