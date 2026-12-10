"""Command line: options, subcommands, file output, ``--check``, and exit codes."""

from __future__ import annotations

import argparse
import math
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal, NoReturn

from ksygen import __version__, datafiles, naming
from ksygen.diagnostics import (
    EXIT_DIFFERENT,
    EXIT_INPUT,
    EXIT_OK,
    EXIT_USAGE,
    Diagnostic,
    KsygenError,
    has_warnings,
    render_all,
)
from ksygen.frontends.cpp import compile_commands
from ksygen.frontends.cpp.args import valid_std
from ksygen.limits import DEFAULT_LIMITS
from ksygen.model import Module
from ksygen.plan import PlanOptions

DEFAULT_STRIP_PREFIXES = ("m_",)
_TOLERANCE_RE = re.compile(r"^(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?$")


class UsageError(Exception):
    """A usage error (exit code 3)."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(f"{self.prog}: {message}")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="ksygen",
        description="Write Kaitai Struct templates (.ksy) from C/C++ headers.",
    )
    parser.add_argument(
        "--version", action="store_true", help="print the ksygen and libclang versions and exit"
    )
    sub = parser.add_subparsers(dest="command", parser_class=_Parser, metavar="<command>")

    cpp = sub.add_parser("cpp", help="write a .ksy from C/C++ headers")
    _add_parse_options(cpp)
    _add_naming_options(cpp)
    cpp.add_argument(
        "-o", dest="output", metavar="<file>", help="output file; '-' or omitted is stdout"
    )
    cpp.add_argument(
        "--compare-draft",
        nargs="?",
        const="",
        metavar="<file>",
        help="also write comparison settings drafted from the template"
        " (--compare-draft=<file>; default <stem>.compare.yaml next to -o)",
    )
    _add_tolerance_option(cpp)
    _add_common_output_options(cpp)

    harness = sub.add_parser(
        "harness", help="write C++ sources that check the layout with a compiler"
    )
    _add_parse_options(harness)
    _add_naming_options(harness)
    harness.add_argument(
        "-o",
        dest="output",
        metavar="<file>",
        help="the static_assert source; '-' or omitted is stdout",
    )
    harness.add_argument(
        "--bit-samples",
        metavar="<dir>",
        help="also write the bit-sample source and the bytes ksygen expects (samples.json)",
    )
    _add_common_output_options(harness)

    draft = sub.add_parser("compare-draft", help="write a comparison-settings draft from any .ksy")
    draft.add_argument("ksy", metavar="<KSY>", help="the template; '-' reads stdin")
    draft.add_argument(
        "-o", dest="output", metavar="<file>", help="output file; '-' or omitted is stdout"
    )
    _add_tolerance_option(draft)
    _add_common_output_options(draft)

    sub.add_parser("targets", help="list the bundled targets")
    sub.add_parser("presets", help="list the presets")
    return parser


def _add_parse_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("headers", nargs="+", metavar="<HEADER>", help="header files; '-' reads stdin")
    p.add_argument(
        "--target",
        required=True,
        metavar="<name or file>",
        help="a bundled target or a target file",
    )
    p.add_argument("--root", required=True, metavar="<type>", help="the root type")
    p.add_argument(
        "--types", action="append", default=[], metavar="<type,...>", help="also write these types"
    )
    p.add_argument(
        "-I", dest="includes", action="append", default=[], metavar="<dir>", help="include folder"
    )
    p.add_argument(
        "-D",
        dest="defines",
        action="append",
        default=[],
        metavar="<NAME[=VAL]>",
        help="define a macro",
    )
    p.add_argument(
        "-U",
        dest="undefines",
        action="append",
        default=[],
        metavar="<NAME>",
        help="undefine a macro",
    )
    p.add_argument(
        "--std",
        metavar="<standard>",
        help="language standard (default: the compilation database's, else c++17)",
    )
    p.add_argument(
        "--compile-commands",
        metavar="<file>",
        help="take include folders, macros, and the standard from a compile_commands.json",
    )
    p.add_argument(
        "--preset",
        action="append",
        default=[],
        metavar="<name>",
        help="a bundled type map (repeatable)",
    )
    p.add_argument(
        "--map",
        dest="maps",
        action="append",
        default=[],
        metavar="<file>",
        help="a user type map (repeatable; user maps override presets, later maps win)",
    )
    p.add_argument(
        "--clang-arg",
        action="append",
        default=[],
        metavar="<arg>",
        help="pass an argument to libclang (repeatable; --clang-arg=-x for one that starts with -)",
    )
    p.add_argument(
        "--stl",
        choices=datafiles.STL_NAMES,
        help="the STL model that sizes the standard library classes (default: the target's)",
    )
    p.add_argument(
        "--system-headers",
        action="store_true",
        help="read the host's standard headers instead of the built-in set "
        "(the output can then depend on the machine)",
    )
    p.add_argument(
        "--stub-missing-includes",
        action="store_true",
        help="read includes that are not found as empty files (warning)",
    )
    p.add_argument("--libclang", metavar="<path>", help="the libclang library to load")
    p.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        metavar="<seconds>",
        help="parse time limit (default 60)",
    )
    p.add_argument(
        "--source-root",
        metavar="<dir>",
        help="base of the paths written in output (default: current folder)",
    )


def _add_naming_options(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--encoding",
        default="UTF-8",
        metavar="<label>",
        help="encoding of char arrays (default UTF-8)",
    )
    p.add_argument("--endian", choices=("le", "be"), help="override the template's endianness")
    strip = p.add_mutually_exclusive_group()
    strip.add_argument(
        "--strip-prefix",
        action="append",
        default=None,
        metavar="<prefix>",
        help="prefix removed from identifiers (repeatable; default m_)",
    )
    strip.add_argument("--no-strip-prefix", action="store_true", help="remove no prefix")
    p.add_argument("--id", metavar="<id>", help="meta.id of the template")


def _add_tolerance_option(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--tolerance",
        type=_tolerance,
        metavar="<value>",
        help="add an absolute tolerance for every float item to the draft",
    )


def _tolerance(text: str) -> str:
    """A tolerance: a decimal number of 0 or more, written back in one fixed form without an
    exponent (``1e-3`` -> ``0.001``), which YAML 1.1 and 1.2 both read as a number."""
    value = float(text) if _TOLERANCE_RE.match(text) else math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of 0 or more")
    fixed = format(Decimal(repr(value)), "f")
    return fixed if "." in fixed else fixed + ".0"


def _add_common_output_options(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--check", action="store_true", help="write nothing; exit 1 if the output files differ"
    )
    p.add_argument("--strict", action="store_true", help="exit 1 if there are warnings")
    p.add_argument(
        "--diagnostics",
        choices=("text", "json"),
        default="text",
        help="diagnostic format on stderr",
    )


@dataclass(slots=True)
class Outcome:
    exit_code: int = EXIT_OK
    diagnostics: list[Diagnostic] = field(default_factory=list)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    fmt = "text"
    try:
        args = parser.parse_args(_optional_values(sys.argv[1:] if argv is None else argv))
        fmt = getattr(args, "diagnostics", "text")
        if args.version:
            return _version(args)
        if args.command is None:
            parser.print_help(sys.stderr)
            return EXIT_USAGE
        if args.command == "targets":
            return _targets()
        if args.command == "presets":
            return _presets()
        if args.command == "cpp":
            outcome = _cpp(args)
        elif args.command == "compare-draft":
            outcome = _compare_draft(args)
        elif args.command == "harness":
            outcome = _harness(args)
        else:  # pragma: no cover - argparse rejects unknown commands
            raise UsageError(f"unknown command {args.command}")
    except UsageError as exc:
        print(f"{exc}", file=sys.stderr)
        return EXIT_USAGE
    except KsygenError as exc:
        _emit(exc.diagnostics, fmt)
        return exc.exit_code
    except SystemExit as exc:  # --help
        return int(exc.code or 0) if not isinstance(exc.code, str) else EXIT_USAGE
    _emit(outcome.diagnostics, fmt)
    return outcome.exit_code


def _optional_values(argv: Sequence[str]) -> list[str]:
    """``--compare-draft`` takes its value only as ``--compare-draft=<file>``, so that a header
    after it is never taken for the draft's file."""
    result = list(argv)
    for index, arg in enumerate(result):
        if arg == "--":
            break
        if arg == "--compare-draft":
            result[index] = "--compare-draft="
    return result


def _emit(diagnostics: Sequence[Diagnostic], fmt: str) -> None:
    lines = render_all(diagnostics, "json" if fmt == "json" else "text")
    if lines:
        sys.stderr.write("\n".join(lines) + "\n")
        sys.stderr.flush()


def _version(args: argparse.Namespace) -> int:
    from ksygen.frontends.cpp import libclang_version  # noqa: PLC0415

    try:
        version = libclang_version(None)
    except KsygenError as exc:
        print(f"ksygen {__version__}")
        _emit(exc.diagnostics, "text")
        return exc.exit_code
    print(f"ksygen {__version__} (libclang {version})")
    return EXIT_OK


def _targets() -> int:
    rows = []
    for name in datafiles.bundled_target_names():
        target = datafiles.load_target(name)
        rows.append((target.name, target.triple, target.description))
    _print_rows(rows)
    return EXIT_OK


def _presets() -> int:
    rows = []
    for name in datafiles.bundled_preset_names():
        preset = datafiles.load_preset(name)
        rows.append((preset.name, preset.description))
    _print_rows(rows)
    return EXIT_OK


def _print_rows(rows: Sequence[tuple[str, ...]]) -> None:
    if not rows:
        return
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]) - 1)]
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=False)]
        cells.append(row[-1])
        print("  ".join(cells).rstrip())


# ---------------------------------------------------------------------------
# cpp


@dataclass(slots=True)
class _Parsed:
    module: Module
    target: str
    cwd: Path
    source_root: Path
    strip_prefixes: tuple[str, ...]
    plan_options: PlanOptions
    maps: datafiles.CombinedMaps | None = None
    std: str = "c++17"
    database: compile_commands.DatabaseArgs | None = None


def _parse_headers(args: argparse.Namespace) -> _Parsed:
    """Check the shared options of ``cpp`` and ``harness`` and parse the headers."""
    from ksygen.frontends.cpp import CppOptions, parse  # noqa: PLC0415

    command = f"ksygen {args.command}"
    if args.std is not None and not valid_std(args.std):
        raise UsageError(f"{command}: --std {args.std!r} is not a language standard")
    if args.timeout <= 0:
        raise UsageError(f"{command}: --timeout must be positive")
    if args.stl is not None and args.system_headers:
        raise UsageError(
            f"{command}: --stl sizes the built-in headers, which --system-headers does not use"
        )
    if args.id is not None and not naming.is_valid_id(args.id):
        raise UsageError(f"{command}: --id {args.id!r} does not match ^[a-z][a-z0-9_]*$")
    if args.check and (args.output is None or args.output == "-"):
        raise UsageError(f"{command}: --check needs -o <file>")
    if args.headers.count("-") > 1:
        raise UsageError(f"{command}: '-' (stdin) can be given once")
    if not args.encoding.strip() or any(c.isspace() for c in args.encoding):
        raise UsageError(f"{command}: --encoding {args.encoding!r} is not an encoding label")

    cwd = Path.cwd()
    source_root = Path(args.source_root) if args.source_root else cwd
    target = datafiles.load_target(args.target)
    type_maps = [datafiles.load_preset(name) for name in args.preset]
    type_maps += [
        datafiles.load_type_map(path, label=_path_label(path, source_root, cwd))
        for path in args.maps
    ]
    maps = datafiles.combine_type_maps(type_maps) if type_maps else None
    database = None
    if args.compile_commands is not None:
        first = None if args.headers[0] == "-" else cwd / args.headers[0]
        database = compile_commands.load(
            cwd / args.compile_commands,
            _path_label(args.compile_commands, source_root, cwd),
            first,
            DEFAULT_LIMITS,
        )
    std = args.std or (database.std if database is not None else None) or "c++17"
    stdin_text = sys.stdin.read() if "-" in args.headers else None
    types = [t.strip() for group in args.types for t in group.split(",") if t.strip()]
    strip_prefixes: tuple[str, ...]
    if args.no_strip_prefix:
        strip_prefixes = ()
    elif args.strip_prefix is not None:
        strip_prefixes = tuple(args.strip_prefix)
    else:
        strip_prefixes = DEFAULT_STRIP_PREFIXES

    options = CppOptions(
        headers=list(args.headers),
        target=target,
        root=args.root,
        types=types,
        includes=[*(database.includes if database else []), *args.includes],
        system_includes=list(database.system_includes) if database else [],
        defines=_defines(database, args.defines),
        undefines=_undefines(database, args.defines, args.undefines),
        std=std,
        clang_args=list(args.clang_arg),
        stl=args.stl,
        system_headers=args.system_headers,
        stub_missing_includes=args.stub_missing_includes,
        maps=maps,
        libclang=args.libclang,
        timeout=args.timeout,
        source_root=source_root,
        cwd=cwd,
        stdin_text=stdin_text,
    )
    module = parse(options).module
    if database is not None:
        entry = _path_label(database.file, source_root, cwd)
        module.diagnostics.append(
            Diagnostic.of(
                "compile-commands",
                f"include folders and macros come from the compilation database entry for {entry}",
            )
        )
    endian: Literal["le", "be"] = "be" if args.endian == "be" else "le"
    plan_options = PlanOptions(
        strip_prefixes=strip_prefixes,
        encoding=args.encoding,
        endian=endian,
        meta_id=args.id,
    )
    return _Parsed(
        module, target.name, cwd, source_root, strip_prefixes, plan_options, maps, std, database
    )


def _defines(database: compile_commands.DatabaseArgs | None, given: Sequence[str]) -> list[str]:
    """The database's macros come first, so the options given override them."""
    return [*(database.defines if database else []), *given]


def _undefines(
    database: compile_commands.DatabaseArgs | None, defines: Sequence[str], given: Sequence[str]
) -> list[str]:
    """-U is applied after every -D, so a database -U of a macro given with -D is dropped."""
    names = {re.split(r"[(=]", define, maxsplit=1)[0] for define in defines}
    taken = [name for name in (database.undefines if database else []) if name not in names]
    return [*taken, *given]


def _cpp(args: argparse.Namespace) -> Outcome:
    from ksygen import ksy_writer, plan  # noqa: PLC0415

    to_stdout = args.output in (None, "-")
    if args.tolerance is not None and args.compare_draft is None:
        raise UsageError("ksygen cpp: --tolerance needs --compare-draft")
    if args.compare_draft == "" and to_stdout:
        raise UsageError("ksygen cpp: --compare-draft needs -o <file> or --compare-draft=<file>")
    if args.compare_draft == "-" and args.check:
        raise UsageError("ksygen cpp: --check needs a file in --compare-draft=<file>")
    parsed = _parse_headers(args)
    module = parsed.module
    built = plan.build(module, parsed.plan_options)
    header = _header_lines(args, parsed)
    text = ksy_writer.write(built, header)
    diagnostics = [*module.diagnostics, *built.diagnostics]
    outputs: list[tuple[str | None, str]] = [(args.output, text)]
    if args.compare_draft is not None:
        from ksygen import compare_draft, ksy_reader  # noqa: PLC0415

        name = f"{built.meta_id}.ksy" if to_stdout else Path(args.output).name
        spec = ksy_reader.read(text, name)
        candidates = parsed.maps.key_candidates() if parsed.maps is not None else frozenset()
        key_types = frozenset(
            t.id for t in built.types if _map_name(module.records[t.record_id].name) in candidates
        )
        draft = compare_draft.draft(
            spec,
            name,
            datafiles.load_compare_names(),
            tolerance=args.tolerance,
            key_types=key_types,
        )
        diagnostics += spec.notes
        outputs.append((args.compare_draft or _draft_path(args.output), draft))
    return _finish(args, diagnostics, outputs)


def _map_name(name: str) -> str:
    """A record's name as type maps spell it: no leading ``::``, no template arguments."""
    return name.split("<", 1)[0].removeprefix("::")


def _draft_path(output: str) -> str:
    """``save.ksy`` -> ``save.compare.yaml``, next to it."""
    path = Path(output)
    stem = path.name.removesuffix(".ksy")
    return str(path.with_name(f"{stem}.compare.yaml"))


def _compare_draft(args: argparse.Namespace) -> Outcome:
    from ksygen import compare_draft, ksy_reader  # noqa: PLC0415

    if args.check and args.output in (None, "-"):
        raise UsageError("ksygen compare-draft: --check needs -o <file>")
    limit = DEFAULT_LIMITS.ksy_bytes
    if args.ksy == "-":
        label = name = "<stdin>"
        text = sys.stdin.read(limit + 1)  # characters; the reader checks the bytes
    else:
        label, name = args.ksy, Path(args.ksy).name
        text = datafiles.read_limited(Path(args.ksy), limit, label, ".ksy input")
    spec = ksy_reader.read(text, label)
    draft = compare_draft.draft(
        spec, name, datafiles.load_compare_names(), tolerance=args.tolerance
    )
    return _finish(args, list(spec.notes), [(args.output, draft)])


def _harness(args: argparse.Namespace) -> Outcome:
    from ksygen import harness_writer, plan  # noqa: PLC0415
    from ksygen.frontends.cpp.args import is_c_standard  # noqa: PLC0415

    if "-" in args.headers:
        raise UsageError("ksygen harness: the checks include the headers, so '-' cannot be used")
    parsed = _parse_headers(args)
    module = parsed.module
    built = plan.build(module, parsed.plan_options)  # the same checks and diagnostics as cpp
    header = _header_lines(args, parsed)
    header.append(
        "Compile it (do not run it) with the include folders and macros of the headers"
        " and the source root as an include folder."
    )
    source = harness_writer.Source(
        includes=[_path_label(h, parsed.source_root, parsed.cwd) for h in args.headers],
        defines=_defines(parsed.database, args.defines),
        undefines=_undefines(parsed.database, args.defines, args.undefines),
        c=is_c_standard(parsed.std),
        prelude=_harness_prelude(parsed, is_c_standard(parsed.std)),
    )
    text = harness_writer.write(module, header, source)
    outputs: list[tuple[str | None, str]] = [(args.output, text)]
    if args.bit_samples is not None:
        folder = Path(args.bit_samples)
        sample_header = [
            *header[:2],
            "Bit samples: compile to an object file (do not run it) and compare the bytes of"
            " each ksygen_sample_<n> with samples.json.",
        ]
        sample_text, expected = harness_writer.write_samples(module, sample_header, source)
        if not args.check:
            folder.mkdir(parents=True, exist_ok=True)
        name = "samples.c" if source.c else "samples.cpp"
        outputs += [(str(folder / name), sample_text), (str(folder / "samples.json"), expected)]
    diagnostics = [*module.diagnostics, *built.diagnostics]
    return _finish(args, diagnostics, outputs)


def _harness_prelude(parsed: _Parsed, c: bool) -> list[str]:
    """The type-map stubs the parse used, and the identifiers its macro patterns blanked."""
    from ksygen.frontends.cpp.virtual_files import map_header  # noqa: PLC0415

    if parsed.maps is None:
        return []
    lines = map_header(parsed.maps, c).splitlines()
    lines += [f"#define {name}" for name in parsed.module.blanked_macros]
    return lines


def _finish(
    args: argparse.Namespace,
    diagnostics: list[Diagnostic],
    outputs: list[tuple[str | None, str]],
) -> Outcome:
    different = _write_outputs(outputs, check=args.check)
    outcome = Outcome(diagnostics=[*diagnostics, *different])
    if different or (args.strict and has_warnings(diagnostics)):
        outcome.exit_code = EXIT_DIFFERENT
    return outcome


def _header_lines(args: argparse.Namespace, parsed: _Parsed) -> list[str]:
    source_root, cwd, strip_prefixes = parsed.source_root, parsed.cwd, parsed.strip_prefixes
    inputs = [_input_label(h, source_root, cwd) for h in args.headers]
    presets = f", presets {', '.join(args.preset)}" if args.preset else ""
    first = (
        f"Generated by ksygen {__version__} from {', '.join(inputs)} "
        f"(target {parsed.target}{presets})."
    )
    if args.command == "cpp":
        first += " Review the TODO comments."
    else:
        first += " Layout checks."
    command = ["ksygen", args.command, *inputs]
    command += ["--target", _target_label(args.target, source_root, cwd)]
    command += ["--root", args.root]
    for group in args.types:
        command += ["--types", group]
    for inc in args.includes:
        command += ["-I", _path_label(inc, source_root, cwd)]
    for define in args.defines:
        command += ["-D", define]
    for undefine in args.undefines:
        command += ["-U", undefine]
    if args.std is not None and (args.std != "c++17" or args.compile_commands is not None):
        command += ["--std", args.std]
    if args.compile_commands is not None:
        command += ["--compile-commands", _path_label(args.compile_commands, source_root, cwd)]
    for preset in args.preset:
        command += ["--preset", preset]
    for path in args.maps:
        command += ["--map", _path_label(path, source_root, cwd)]
    if args.stl is not None:
        command += ["--stl", args.stl]
    if args.system_headers:
        command += ["--system-headers"]
    if args.stub_missing_includes:
        command += ["--stub-missing-includes"]
    for arg in args.clang_arg:
        command += [f"--clang-arg={arg}"] if arg.startswith("-") else ["--clang-arg", arg]
    if args.encoding != "UTF-8":
        command += ["--encoding", args.encoding]
    if args.endian is not None:
        command += ["--endian", args.endian]
    if args.no_strip_prefix:
        command += ["--no-strip-prefix"]
    elif strip_prefixes != DEFAULT_STRIP_PREFIXES:
        for prefix in strip_prefixes:
            command += ["--strip-prefix", prefix]
    if args.id is not None:
        command += ["--id", args.id]
    if args.output not in (None, "-"):
        command += ["-o", _path_label(args.output, source_root, cwd)]
    if getattr(args, "bit_samples", None) is not None:
        command += ["--bit-samples", _path_label(args.bit_samples, source_root, cwd)]
    return [first, "Regenerate: " + " ".join(_shell_word(w) for w in command)]


def _input_label(header: str, source_root: Path, cwd: Path) -> str:
    if header == "-":
        return "<stdin>"
    return _path_label(header, source_root, cwd)


def _target_label(spec: str, source_root: Path, cwd: Path) -> str:
    return _path_label(spec, source_root, cwd) if datafiles.looks_like_path(spec) else spec


def _path_label(path: str, source_root: Path, cwd: Path) -> str:
    full = os.path.normpath(os.path.join(cwd, path))
    try:
        relative = os.path.relpath(full, os.path.normpath(os.path.join(cwd, source_root)))
    except ValueError:
        return os.path.basename(full)
    return relative.replace("\\", "/")


def _shell_word(word: str) -> str:
    if word and all(c.isalnum() or c in "-_./:=+,@%<>" for c in word):
        return word
    return "'" + word.replace("'", "'\\''") + "'"


def _write_outputs(outputs: list[tuple[str | None, str]], *, check: bool) -> list[Diagnostic]:
    """Write each output. With ``check``, write nothing and return a note for each file that
    is not up to date."""
    different: list[Diagnostic] = []
    for path, text in outputs:
        data = text.encode("utf-8")
        if path is None or path == "-":
            sys.stdout.flush()
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
            continue
        target = Path(path)
        if check:
            try:
                if target.read_bytes() == data:
                    continue
                problem = "differs from what ksygen would write"
            except FileNotFoundError:
                problem = "does not exist"
            except OSError as exc:
                problem = f"cannot be read: {exc.strerror or exc}"
            different.append(Diagnostic.of("check", f"{path} {problem}"))
            continue
        try:
            target.write_bytes(data)
        except OSError as exc:
            raise KsygenError(
                [Diagnostic.of("data-file", f"cannot write {path}: {exc.strerror or exc}")],
                EXIT_INPUT,
            ) from exc
    return different
