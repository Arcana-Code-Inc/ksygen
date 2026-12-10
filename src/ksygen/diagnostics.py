"""Diagnostics: the record, the code table, ordering, and rendering."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

Severity = Literal["error", "warning", "note"]

EXIT_OK = 0
EXIT_DIFFERENT = 1
EXIT_INPUT = 2
EXIT_USAGE = 3
EXIT_ENVIRONMENT = 4

CODES: dict[str, Severity] = {
    # Errors
    "parse": "error",
    "parse-timeout": "error",
    "parser-crash": "error",
    "missing-include": "error",
    "root-not-found": "error",
    "unknown-type": "error",
    "incomplete-type": "error",
    "data-file": "error",
    "limit": "error",
    "libclang": "error",
    "internal": "error",
    # Warnings
    "pointer": "warning",
    "virtual": "warning",
    "union": "warning",
    "inheritance": "warning",
    "flexible-array": "warning",
    "stl-container": "warning",
    "opaque": "warning",
    "long-double": "warning",
    "wchar-utf32": "warning",
    "unsupported-type": "warning",
    "enum-alias": "warning",
    "endian-bits": "warning",
    "stub-include": "warning",
    "path": "warning",
    "map-warn": "warning",
    "large-repeat": "warning",
    # Notes
    "libclang-version": "note",
    "compile-commands": "note",
    "skipped": "note",
    "check": "note",
}

_KEYS = ("severity", "code", "message", "file", "line", "column", "item")


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One diagnostic. The severity always follows the code."""

    severity: Severity
    code: str
    message: str
    file: str | None = None
    line: int | None = None
    column: int | None = None
    item: str | None = None

    @classmethod
    def of(
        cls,
        code: str,
        message: str,
        *,
        file: str | None = None,
        line: int | None = None,
        column: int | None = None,
        item: str | None = None,
    ) -> Diagnostic:
        """Make a diagnostic whose severity comes from the code table."""
        return cls(CODES[code], code, message, file, line, column, item)

    def to_json_obj(self) -> dict[str, object]:
        obj: dict[str, object] = {}
        for key in _KEYS:
            value = getattr(self, key)
            if value is not None:
                obj[key] = value
        return obj

    @classmethod
    def from_json_obj(cls, obj: Mapping[str, object]) -> Diagnostic:
        """Read a diagnostic written by :meth:`to_json_obj`. Raises ValueError."""
        code = obj.get("code")
        message = obj.get("message")
        if not isinstance(code, str) or code not in CODES:
            raise ValueError(f"unknown diagnostic code: {code!r}")
        if not isinstance(message, str):
            raise ValueError("diagnostic message is not a string")
        file = obj.get("file")
        item = obj.get("item")
        line = obj.get("line")
        column = obj.get("column")
        if file is not None and not isinstance(file, str):
            raise ValueError("diagnostic file is not a string")
        if item is not None and not isinstance(item, str):
            raise ValueError("diagnostic item is not a string")
        for value in (line, column):
            if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
                raise ValueError("diagnostic position is not an integer")
        return cls.of(
            code,
            message,
            file=file,
            line=line if isinstance(line, int) else None,
            column=column if isinstance(column, int) else None,
            item=item,
        )


class KsygenError(Exception):
    """Stops a run. Carries the diagnostics to report and the exit code."""

    def __init__(self, diagnostics: Iterable[Diagnostic], exit_code: int = EXIT_INPUT) -> None:
        self.diagnostics = list(diagnostics)
        self.exit_code = exit_code
        super().__init__("; ".join(d.message for d in self.diagnostics))


def fail(code: str, message: str, **where: str | int | None) -> KsygenError:
    """Make the error for one diagnostic, with the exit code that belongs to its code."""
    diagnostic = Diagnostic.of(
        code,
        message,
        file=_opt_str(where.get("file")),
        line=_opt_int(where.get("line")),
        column=_opt_int(where.get("column")),
        item=_opt_str(where.get("item")),
    )
    exit_code = EXIT_ENVIRONMENT if code == "libclang" else EXIT_INPUT
    return KsygenError([diagnostic], exit_code)


def _opt_str(value: str | int | None) -> str | None:
    return value if isinstance(value, str) else None


def _opt_int(value: str | int | None) -> int | None:
    return value if isinstance(value, int) else None


def ordered(diagnostics: Iterable[Diagnostic]) -> list[Diagnostic]:
    """Order for output: by file, line, column, then code; those without a file last."""
    located: list[Diagnostic] = []
    unlocated: list[Diagnostic] = []
    for diagnostic in diagnostics:
        (located if diagnostic.file is not None else unlocated).append(diagnostic)
    located.sort(key=lambda d: (d.file or "", d.line or 0, d.column or 0, d.code))
    return located + unlocated


def unique(diagnostics: Iterable[Diagnostic]) -> list[Diagnostic]:
    """Drop exact repeats, keeping the first."""
    seen: set[Diagnostic] = set()
    result: list[Diagnostic] = []
    for diagnostic in diagnostics:
        if diagnostic not in seen:
            seen.add(diagnostic)
            result.append(diagnostic)
    return result


def render_text(diagnostic: Diagnostic) -> str:
    location = ""
    if diagnostic.file is not None:
        location = diagnostic.file
        if diagnostic.line is not None:
            location += f":{diagnostic.line}"
            if diagnostic.column is not None:
                location += f":{diagnostic.column}"
        location += ": "
    return f"{location}{diagnostic.severity}[{diagnostic.code}]: {_one_line(diagnostic.message)}"


def render_json(diagnostic: Diagnostic) -> str:
    return json.dumps(diagnostic.to_json_obj(), ensure_ascii=False)


def summary(diagnostics: Iterable[Diagnostic]) -> dict[str, int]:
    counts = {"errors": 0, "warnings": 0, "notes": 0}
    for diagnostic in diagnostics:
        counts[diagnostic.severity + "s"] += 1
    return counts


def render_all(diagnostics: Iterable[Diagnostic], fmt: Literal["text", "json"]) -> list[str]:
    """Lines to write to stderr, in output order."""
    items = ordered(unique(diagnostics))
    if fmt == "json":
        lines = [render_json(d) for d in items]
        lines.append(json.dumps({"summary": summary(items)}))
        return lines
    return [render_text(d) for d in items]


def has_warnings(diagnostics: Iterable[Diagnostic]) -> bool:
    return any(d.severity == "warning" for d in diagnostics)


def _one_line(text: str) -> str:
    return " ".join(text.split())
