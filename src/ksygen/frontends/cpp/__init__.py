"""The C/C++ front end: options -> Module, through the libclang worker process.

The parent process never imports ``clang.cindex``. It builds a request, runs the worker with a
time limit and an output limit, and reads the Module back.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from ksygen.datafiles import CombinedMaps, StlName, Target, load_stl
from ksygen.diagnostics import EXIT_ENVIRONMENT, Diagnostic, KsygenError, fail
from ksygen.frontends.cpp.args import clang_args, is_c_standard
from ksygen.frontends.cpp.libclang import locate
from ksygen.frontends.cpp.virtual_files import builtin_headers, map_header
from ksygen.frontends.cpp.worker import PROTOCOL
from ksygen.limits import DEFAULT_LIMITS, Limits
from ksygen.model import Module, module_from_json

MAIN_FILE = "__ksygen_main__.hpp"
STDIN_FILE = "__ksygen_stdin__.h"
STDIN_LABEL = "<stdin>"

# Environment variables passed to the worker when the built-in headers are used. Everything
# else (include paths, compiler overrides) is left out so the output does not depend on them.
_ENV_KEEP = (
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "TEMP",
    "TMP",
    "TMPDIR",
    "PATH",
    "PATHEXT",
    "COMSPEC",
)


@dataclass(slots=True)
class CppOptions:
    headers: list[str]
    target: Target
    root: str
    types: list[str] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    system_includes: list[str] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)
    undefines: list[str] = field(default_factory=list)
    std: str = "c++17"
    clang_args: list[str] = field(default_factory=list)
    libclang: str | None = None
    timeout: float = 60.0
    source_root: Path = field(default_factory=Path.cwd)
    cwd: Path = field(default_factory=Path.cwd)
    stdin_text: str | None = None
    system_headers: bool = False
    stub_missing_includes: bool = False
    stl: StlName | None = None  # None: the target's default
    maps: CombinedMaps | None = None
    limits: Limits = DEFAULT_LIMITS


@dataclass(slots=True)
class ParseResult:
    module: Module
    libclang_version: str


def parse(options: CppOptions) -> ParseResult:
    """Parse the headers and extract the Module. Raises KsygenError."""
    request = build_request(options)
    response = run_worker(request, options.timeout, options.limits, options.system_headers)
    version = str(response.get("libclang_version", "unknown"))
    status = response.get("status")
    if status == "libclang":
        raise KsygenError(
            [
                Diagnostic.of(
                    "libclang", str(response.get("message", "libclang could not be loaded"))
                )
            ],
            EXIT_ENVIRONMENT,
        )
    if status == "error":
        raw = response.get("diagnostics")
        if not isinstance(raw, list):
            raise fail("parser-crash", "the parser worker returned a malformed error")
        try:
            diagnostics = [Diagnostic.from_json_obj(d) for d in raw]
        except (ValueError, AttributeError) as exc:
            raise fail(
                "parser-crash", f"the parser worker returned a malformed error: {exc}"
            ) from exc
        raise KsygenError(diagnostics)
    if status != "ok":
        raise fail("parser-crash", "the parser worker returned an unknown status")
    try:
        module = module_from_json(response.get("module"))
    except ValueError as exc:
        raise fail("parser-crash", f"the parser worker returned a malformed model: {exc}") from exc
    module.diagnostics.append(Diagnostic.of("libclang-version", f"libclang {version}"))
    return ParseResult(module, version)


def libclang_version(libclang_path: str | None, timeout: float = 60.0) -> str:
    """The version of the libclang that would be loaded. Raises KsygenError (exit 4)."""
    request = {"protocol": PROTOCOL, "op": "version", "libclang": locate(libclang_path)}
    response = run_worker(request, timeout, DEFAULT_LIMITS, system_headers=False)
    if response.get("status") != "ok":
        raise KsygenError(
            [
                Diagnostic.of(
                    "libclang", str(response.get("message", "libclang could not be loaded"))
                )
            ],
            EXIT_ENVIRONMENT,
        )
    return str(response.get("libclang_version", "unknown"))


def build_request(options: CppOptions) -> dict[str, Any]:
    cwd = options.cwd
    main_path = _slash(cwd / MAIN_FILE)
    lines: list[str] = []
    unsaved: list[list[str]] = []
    labels = {main_path: "<main>"}
    for header in options.headers:
        if header == "-":
            stdin_path = _slash(cwd / STDIN_FILE)
            unsaved.append([stdin_path, options.stdin_text or ""])
            labels[stdin_path] = STDIN_LABEL
            lines.append(f'#include "{stdin_path}"')
            continue
        path = (cwd / header).resolve()
        if not path.is_file():
            raise fail("missing-include", f"cannot read the header {header}")
        lines.append(f'#include "{_slash(path)}"')
    unsaved.insert(0, [main_path, "\n".join(lines) + "\n"])
    includes = [_slash((cwd / inc).resolve()) for inc in options.includes]
    args = clang_args(
        triple=options.target.triple,
        target_args=options.target.clang_args,
        std=options.std,
        includes=includes,
        system_includes=[_slash((cwd / inc).resolve()) for inc in options.system_includes],
        defines=options.defines,
        undefines=options.undefines,
        system_headers=options.system_headers,
        extra=options.clang_args,
    )
    stl = None if options.system_headers else load_stl(options.stl or options.target.stl)
    return {
        "protocol": PROTOCOL,
        "op": "parse",
        "libclang": locate(options.libclang),
        "main_file": main_path,
        "unsaved": unsaved,
        "virtual_labels": labels,
        "args": args,
        "builtin_headers": None if stl is None else builtin_headers(stl),
        "stl": None if stl is None else {"name": stl.name, "pointer_bits": stl.pointer_bits},
        "stub_missing_includes": options.stub_missing_includes,
        "type_map": _type_map_request(options),
        "root": options.root,
        "types": list(options.types),
        "target": options.target.name,
        "triple": options.target.triple,
        "source_root": str(options.source_root.resolve()),
        "limits": options.limits.to_json_obj(),
    }


def _type_map_request(options: CppOptions) -> dict[str, Any] | None:
    """The stub header and the entries the extractor needs, or None without maps."""
    maps = options.maps
    if maps is None or not maps.names:
        return None
    return {
        "header": map_header(maps, is_c_standard(options.std)),
        "entries": {key: dataclasses.asdict(entry) for key, entry in maps.types.items()},
        "macro_patterns": list(maps.macro_patterns),
        "stub_includes": list(maps.stub_includes),
    }


def run_worker(
    request: dict[str, Any], timeout: float, limits: Limits, system_headers: bool
) -> dict[str, Any]:
    """Run the worker with a time limit and an output limit. Raises KsygenError."""
    command = _worker_command()
    env = dict(os.environ) if system_headers else _clean_env()
    payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=creationflags,
        )
    except OSError as exc:
        raise fail("parser-crash", f"the parser worker could not start: {exc}") from exc
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    out = _Reader(process.stdout, limits.worker_output_bytes, process)
    err = _Reader(process.stderr, 64 * 1024, None)
    writer = threading.Thread(target=_feed, args=(process.stdin, payload), daemon=True)
    for thread in (out.thread, err.thread, writer):
        thread.start()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise fail("parse-timeout", f"parsing took longer than {timeout:g} seconds") from None
    finally:
        out.thread.join(5)
        err.thread.join(5)
        writer.join(5)
    if out.exceeded:
        raise fail(
            "limit", f"the parser worker output is larger than {limits.worker_output_bytes} bytes"
        )
    if process.returncode != 0:
        detail = _last_line(err.data())
        message = f"the parser worker stopped with exit code {process.returncode}"
        raise fail("parser-crash", f"{message}: {detail}" if detail else message)
    try:
        response = json.loads(out.data().decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:  # deep nesting: RecursionError
        raise fail("parser-crash", f"the parser worker returned malformed output: {exc}") from exc
    if not isinstance(response, dict):
        raise fail("parser-crash", "the parser worker returned malformed output")
    return response


def _worker_command() -> list[str]:
    """``-I`` keeps the current folder and user site-packages out of the worker's imports."""
    return [sys.executable, "-I", "-m", "ksygen.frontends.cpp.worker"]


class _Reader:
    def __init__(
        self, stream: IO[bytes], limit: int, process: subprocess.Popen[bytes] | None
    ) -> None:
        self.stream = stream
        self.limit = limit
        self.process = process
        self.chunks: list[bytes] = []
        self.size = 0
        self.exceeded = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while True:
            chunk = self.stream.read(65536)
            if not chunk:
                break
            if self.size + len(chunk) > self.limit:
                if self.process is not None:
                    self.exceeded = True
                    self.process.kill()
                    break
                continue  # stderr: keep the first part, drop the rest
            self.chunks.append(chunk)
            self.size += len(chunk)

    def data(self) -> bytes:
        return b"".join(self.chunks)


def _feed(stream: IO[bytes], payload: bytes) -> None:
    with contextlib.suppress(OSError):
        stream.write(payload)
    with contextlib.suppress(OSError):
        stream.close()


def _clean_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.upper() in _ENV_KEEP:
            env[key] = value
    return env


def _last_line(data: bytes) -> str:
    text = data.decode("utf-8", "replace").strip()
    return text.splitlines()[-1] if text else ""


def _slash(path: Path) -> str:
    return str(path).replace("\\", "/")
