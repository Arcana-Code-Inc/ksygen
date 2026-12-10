"""The libclang worker: ``python -I -m ksygen.frontends.cpp.worker``.

Reads one JSON request on stdin and writes one JSON response on stdout. The protocol is internal
and versioned with the package. Statuses: ``ok`` (with the Module), ``error`` (diagnostics,
exit code 2), and ``libclang`` (libclang could not be loaded, exit code 4).
"""

from __future__ import annotations

import contextlib
import fnmatch
import gc
import json
import os
import re
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ksygen.diagnostics import Diagnostic, KsygenError
from ksygen.frontends.cpp import libclang
from ksygen.frontends.cpp.extract import Extractor, PathMap, file_label
from ksygen.frontends.cpp.virtual_files import MAP_HEADER, PROBE_HEADER, PROBE_TEXT
from ksygen.limits import Limits
from ksygen.model import module_to_json

PROTOCOL = 1
_UNDEFINED_STD = "implicit instantiation of undefined template 'std::"
_KEEP_GOING = 0x200  # CXTranslationUnit_KeepGoing: do not stop at the first fatal error
_NOT_FOUND = re.compile(r"^'([^']+)' file not found$")
# One part of an include name that may become a stub file: no "..", no drive, no device.
_SAFE_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*$")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_MAX_MACRO_NAME = 256  # longer identifiers are not matched against macro patterns
_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*[<"]([^>"\r\n]+)[>"]', re.MULTILINE)
_MAP_LABEL = "<ksygen>/" + MAP_HEADER
_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def main() -> int:
    raw = sys.stdin.buffer.read()
    try:
        request = json.loads(raw.decode("utf-8"))
        if not isinstance(request, dict) or request.get("protocol") != PROTOCOL:
            raise ValueError("bad request")
    except (UnicodeDecodeError, ValueError) as exc:
        print(f"ksygen worker: bad request: {exc}", file=sys.stderr)
        return 1
    response = handle(request)
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode("utf-8"))
    sys.stdout.flush()
    return 0


def handle(request: dict[str, Any]) -> dict[str, Any]:
    try:
        cindex, version = libclang.load(request.get("libclang"))
    except libclang.LibclangError as exc:
        return {"status": "libclang", "message": str(exc)}
    if request.get("op") == "version":
        return {"status": "ok", "libclang_version": version}
    try:
        module_json = _parse(cindex, request)
    except KsygenError as exc:
        return {
            "status": "error",
            "libclang_version": version,
            "diagnostics": [d.to_json_obj() for d in exc.diagnostics],
        }
    return {"status": "ok", "libclang_version": version, "module": module_json}


def _parse(cindex: Any, request: dict[str, Any]) -> dict[str, Any]:
    limits = Limits.from_json_obj(request.get("limits", {}))
    with tempfile.TemporaryDirectory(prefix="ksygen-", ignore_cleanup_errors=True) as tmp:
        include_dir = Path(tmp) / "include"
        include_dir.mkdir()
        builtin: dict[str, str] = request.get("builtin_headers") or {}
        for name, text in builtin.items():
            target = include_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        probe = include_dir / PROBE_HEADER
        probe.write_text(PROBE_TEXT, encoding="utf-8", newline="\n")
        builtin_dir = str(include_dir)

        args: list[str] = list(request["args"])
        if builtin:
            args.extend(["-isystem", builtin_dir])
        args.extend(["-include", str(probe)])
        unsaved = [(path, text) for path, text in request["unsaved"]]
        paths = PathMap(
            source_root=request["source_root"],
            builtin_dir=builtin_dir,
            virtual=dict(request.get("virtual_labels", {})),
        )
        type_map: dict[str, Any] | None = request.get("type_map")
        map_stub_dir = Path(tmp) / "map-stubs"
        scanner = None
        if type_map is not None:
            map_path = include_dir / MAP_HEADER
            map_path.write_text(type_map["header"], encoding="utf-8", newline="\n")
            args.extend(["-include", str(map_path)])
            scanner = _MapScanner(type_map, unsaved, skip=(include_dir, Path(tmp)))
        index = cindex.Index.create()
        stub = bool(request.get("stub_missing_includes"))
        options = cindex.TranslationUnit.PARSE_SKIP_FUNCTION_BODIES
        if stub:
            options |= _KEEP_GOING  # report every missing include, not only the first
        stub_dir = Path(tmp) / "stubs"
        stubbed: list[Diagnostic] = []
        tu = None
        try:
            while True:
                tu = _translation_unit(
                    cindex, index, request["main_file"], args=args, unsaved=unsaved, options=options
                )
                errors = _clang_errors(cindex, tu, paths, request.get("stl"))
                changed = scanner is not None and scanner.update(tu, args, map_stub_dir)
                new = _stub_includes(errors, stub_dir, len(stubbed), limits) if stub else []
                if not new and not changed:
                    break
                if new and not stubbed:
                    args.extend(["-idirafter", str(stub_dir)])
                stubbed.extend(new)
            if errors:
                raise KsygenError(errors)
            extractor = Extractor(
                cindex,
                tu,
                target=request["target"],
                triple=request["triple"],
                paths=paths,
                limits=limits,
                stl=request.get("stl"),
                type_map=None if type_map is None else type_map["entries"],
            )
            module = extractor.run(request["root"], list(request.get("types", [])))
            if scanner is not None:
                module.blanked_macros = sorted(scanner.defined)
            probes = extractor.probe_source()
            if probes:
                values = _probe_pass(
                    cindex, index, request, args=args, unsaved=unsaved, probes=probes
                )
                extractor.apply_base_offsets(values)
            module.diagnostics[:0] = stubbed
            return module_to_json(module)
        finally:
            del tu
            del index
            gc.collect()


def _translation_unit(
    cindex: Any,
    index: Any,
    main_file: str,
    *,
    args: list[str],
    unsaved: list[tuple[str, str]],
    options: int,
) -> Any:
    try:
        return index.parse(main_file, args=args, unsaved_files=unsaved, options=options)
    except cindex.TranslationUnitLoadError as exc:
        raise KsygenError(
            [Diagnostic.of("parse", f"libclang could not parse the input: {exc}")]
        ) from exc


def _stub_includes(
    errors: list[Diagnostic], stub_dir: Path, count: int, limits: Limits
) -> list[Diagnostic]:
    """Write an empty file for each include that was not found and has a plain relative name
    (``Engine/Core.h``), and return a ``stub-include`` warning for each. Other names stay
    ``missing-include`` errors, so nothing is written outside ``stub_dir``."""
    warnings: list[Diagnostic] = []
    for error in errors:
        match = _NOT_FOUND.match(error.message) if error.code == "missing-include" else None
        if match is None:
            continue
        name = match.group(1).replace("\\", "/")
        parts = name.split("/")
        if not all(_safe_part(p) for p in parts):
            continue
        path = stub_dir.joinpath(*parts)
        if path.exists():
            continue
        if count + len(warnings) >= limits.stubbed_includes:
            raise KsygenError(
                [
                    Diagnostic.of(
                        "limit",
                        f"more than {limits.stubbed_includes} includes would be read as "
                        "empty files",
                    )
                ]
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        warnings.append(
            Diagnostic.of(
                "stub-include",
                f"{name} was not found and is read as an empty file",
                file=error.file,
                line=error.line,
                column=error.column,
            )
        )
    return warnings


def _safe_part(part: str) -> bool:
    if not _SAFE_PART.match(part):
        return False
    return part.split(".", maxsplit=1)[0].upper() not in _DEVICE_NAMES


class _MapScanner:
    """Reads the files a parse reached for what the type maps act on: identifiers that match
    a macro pattern (defined as empty for the next parse) and include names that match a
    stub-include pattern (written as empty files in a folder searched before the others)."""

    def __init__(
        self, type_map: dict[str, Any], unsaved: list[tuple[str, str]], skip: tuple[Path, ...]
    ) -> None:
        self.patterns = [re.compile(p) for p in type_map.get("macro_patterns", [])]
        self.globs: list[str] = list(type_map.get("stub_includes", []))
        self.unsaved = dict(unsaved)
        self.skip = tuple(str(p.resolve()) for p in skip)
        self.defined: set[str] = set()
        self.stubbed: set[str] = set()
        self.texts: dict[str, str] = {}

    def update(self, tu: Any, args: list[str], stub_dir: Path) -> bool:
        """Add what the last parse revealed to ``args``; True when something was added."""
        if not self.patterns and not self.globs:
            return False
        macros: set[str] = set()
        names: set[str] = set()
        for text in self._texts(tu):
            if self.patterns:
                for word in set(_IDENTIFIER.findall(text)) - self.defined:
                    if len(word) <= _MAX_MACRO_NAME and any(
                        p.fullmatch(word) for p in self.patterns
                    ):
                        macros.add(word)
            for written in _INCLUDE.findall(text):
                name = written.replace("\\", "/")
                if name not in self.stubbed and any(
                    fnmatch.fnmatchcase(name, glob) for glob in self.globs
                ):
                    names.add(name)
        self.defined |= macros
        args.extend(f"-D{word}=" for word in sorted(macros))
        added = False
        for name in sorted(names):
            self.stubbed.add(name)
            parts = name.split("/")
            if not all(_safe_part(p) for p in parts):
                continue
            path = stub_dir.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
            added = True
        if added and str(stub_dir) not in args:
            args[0:0] = ["-I", str(stub_dir)]
        return bool(macros) or added

    def _texts(self, tu: Any) -> Iterator[str]:
        files = [str(tu.spelling)] + [str(inc.include.name) for inc in tu.get_includes()]
        for name in dict.fromkeys(files):
            text = self.texts.get(name)
            if text is None:
                text = self._read(name)
                self.texts[name] = text
            yield text

    def _read(self, name: str) -> str:
        if name in self.unsaved:
            return self.unsaved[name]
        path = Path(name)
        with contextlib.suppress(OSError):
            if not str(path.resolve()).startswith(self.skip):
                return path.read_bytes().decode("utf-8", errors="replace")
        return ""


def _probe_pass(
    cindex: Any,
    index: Any,
    request: dict[str, Any],
    *,
    args: list[str],
    unsaved: list[tuple[str, str]],
    probes: str,
) -> dict[str, int] | None:
    """Parse again with the probe enum appended to the main file and read its values.

    Access checking is turned off for this parse only, so that ``offsetof`` can name private
    members. It does not change any layout. Returns None when the probes do not compile.
    """
    main_file = request["main_file"]
    files = [
        (path, text + chr(10) + probes if path == main_file else text) for path, text in unsaved
    ]
    options = cindex.TranslationUnit.PARSE_SKIP_FUNCTION_BODIES
    try:
        tu = index.parse(
            main_file,
            args=[*args, "-Xclang", "-fno-access-control"],
            unsaved_files=files,
            options=options,
        )
    except cindex.TranslationUnitLoadError:
        return None
    try:
        if any(d.severity >= cindex.Diagnostic.Error for d in tu.diagnostics):
            return None
        values: dict[str, int] = {}
        for cursor in tu.cursor.get_children():
            if (
                cursor.kind == cindex.CursorKind.ENUM_DECL
                and cursor.spelling == "__ksygen_base_probes"
            ):
                for constant in cursor.get_children():
                    values[constant.spelling] = int(constant.enum_value)
        return values
    finally:
        del tu


def _clang_errors(
    cindex: Any, tu: Any, paths: PathMap, stl: dict[str, Any] | None = None
) -> list[Diagnostic]:
    errors: list[Diagnostic] = []
    for diag in tu.diagnostics:
        if diag.severity < cindex.Diagnostic.Error:
            continue
        message = str(diag.spelling)
        code = "missing-include" if message.endswith("file not found") else "parse"
        if message.startswith("unknown type name "):
            code = "unknown-type"
        if stl is not None and message.startswith(_UNDEFINED_STD):
            # The stubs are declarations only when the target's pointers are another width.
            code = "incomplete-type"
            message += (
                f" (the {stl['name']} STL model has sizes only for "
                f"{stl['pointer_bits']}-bit pointers)"
            )
        location = diag.location
        label = None if location.file is None else file_label(location.file.name, paths)
        if label == _MAP_LABEL:
            code = "data-file"
            message = f"the stubs written from the type maps do not compile: {message}"
        if location.file is not None:
            errors.append(
                Diagnostic.of(
                    code,
                    message,
                    file=label,
                    line=location.line,
                    column=location.column,
                )
            )
        else:
            errors.append(Diagnostic.of(code, message))
    return errors


if __name__ == "__main__":
    os.environ.pop("PYTHONSTARTUP", None)
    sys.exit(main())
