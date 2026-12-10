"""The libclang worker process: the protocol, time limit, crashes, and libclang loading."""

from __future__ import annotations

import ast
import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from ksygen import datafiles
from ksygen.diagnostics import KsygenError
from ksygen.frontends import cpp
from ksygen.frontends.cpp import CppOptions, libclang_version, parse, run_worker
from ksygen.limits import DEFAULT_LIMITS, Limits

SRC = Path(__file__).resolve().parents[2] / "src" / "ksygen"


def options(tmp_path: Path, text: str = "struct A { int a; };\n", **kw: object) -> CppOptions:
    (tmp_path / "a.h").write_text(text, encoding="utf-8")
    return CppOptions(
        headers=["a.h"],
        target=datafiles.load_target("msvc-x64"),
        root="A",
        cwd=tmp_path,
        source_root=tmp_path,
        **kw,  # type: ignore[arg-type]
    )


def test_normal_parse(tmp_path: Path) -> None:
    result = parse(options(tmp_path))
    assert result.module.records["A"].size == 4
    assert result.libclang_version.startswith("clang version")
    assert any(d.code == "libclang-version" for d in result.module.diagnostics)


def test_version() -> None:
    assert libclang_version(None).startswith("clang version")


def test_missing_libclang_is_an_environment_error(tmp_path: Path) -> None:
    with pytest.raises(KsygenError) as info:
        parse(options(tmp_path, libclang=str(tmp_path / "nope.dll")))
    assert info.value.exit_code == 4
    assert info.value.diagnostics[0].code == "libclang"


def test_libclang_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KSYGEN_LIBCLANG", str(tmp_path / "env-libclang.dll"))
    with pytest.raises(KsygenError) as info:
        parse(options(tmp_path))
    assert info.value.exit_code == 4
    assert "env-libclang.dll" in info.value.diagnostics[0].message


def test_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cpp, "_worker_command", lambda: [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    with pytest.raises(KsygenError) as info:
        parse(options(tmp_path, timeout=0.5))
    assert info.value.diagnostics[0].code == "parse-timeout"
    assert info.value.exit_code == 2


def test_killed_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cpp,
        "_worker_command",
        lambda: [sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(9)"],
    )
    with pytest.raises(KsygenError) as info:
        parse(options(tmp_path))
    assert info.value.diagnostics[0].code == "parser-crash"
    assert "boom" in info.value.diagnostics[0].message


@pytest.mark.parametrize(
    "output",
    [
        "not json",
        "[1, 2]",
        '{"status": "ok", "module": {"target": 1}}',
        '{"status": "error", "diagnostics": [{"code": "nope", "message": "x"}]}',
        '{"status": "strange"}',
    ],
)
def test_malformed_worker_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str
) -> None:
    script = f"import sys; sys.stdin.read(); sys.stdout.write({output!r})"
    monkeypatch.setattr(cpp, "_worker_command", lambda: [sys.executable, "-c", script])
    with pytest.raises(KsygenError) as info:
        parse(options(tmp_path))
    assert info.value.diagnostics[0].code == "parser-crash"


def test_worker_output_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = "import sys; sys.stdin.read(); sys.stdout.write('x' * 100000)"
    monkeypatch.setattr(cpp, "_worker_command", lambda: [sys.executable, "-c", script])
    with pytest.raises(KsygenError) as info:
        run_worker({}, 30, Limits(worker_output_bytes=1000), system_headers=False)
    assert info.value.diagnostics[0].code == "limit"


def test_worker_starts_isolated() -> None:
    command = cpp._worker_command()
    assert command[1:] == ["-I", "-m", "ksygen.frontends.cpp.worker"]


def test_parent_never_imports_clang() -> None:
    code = (
        "import sys, ksygen.cli, ksygen.frontends.cpp, ksygen.plan, ksygen.ksy_writer;"
        "print('clang' in sys.modules or 'clang.cindex' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


NETWORK_MODULES = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "asyncio", "requests"}


def test_no_network_module_is_imported() -> None:
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert name.split(".")[0] not in NETWORK_MODULES, f"{path.name} imports {name}"


def test_default_limits_are_sent(tmp_path: Path) -> None:
    request = cpp.build_request(options(tmp_path))
    assert Limits.from_json_obj(request["limits"]) == DEFAULT_LIMITS
    assert "-nostdinc" in request["args"]
    assert request["builtin_headers"]["cstdint"]
    assert request["stl"] == {"name": "msvc", "pointer_bits": 64}
    assert request["stub_missing_includes"] is False


def test_system_headers_request(tmp_path: Path) -> None:
    request = cpp.build_request(options(tmp_path, system_headers=True))
    assert "-nostdinc" not in request["args"]
    assert request["builtin_headers"] is None and request["stl"] is None
    assert parse(options(tmp_path, system_headers=True)).module.records["A"].size == 4


def test_stubbed_includes_stop_at_the_limit(tmp_path: Path) -> None:
    text = "".join(f'#include "missing{i}.h"\n' for i in range(5)) + "struct A { int a; };\n"
    limits = dataclasses.replace(DEFAULT_LIMITS, stubbed_includes=4)
    with pytest.raises(KsygenError) as info:
        parse(options(tmp_path, text, stub_missing_includes=True, limits=limits))
    assert info.value.diagnostics[0].code == "limit"
    module = parse(options(tmp_path, text, stub_missing_includes=True)).module
    assert [d.code for d in module.diagnostics].count("stub-include") == 5
