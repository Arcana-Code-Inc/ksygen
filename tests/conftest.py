"""Shared test helpers: the ``--update-goldens`` option and an in-process CLI runner."""

from __future__ import annotations

import io
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from ksygen import __version__
from ksygen.cli import main

TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures"
GOLDEN = TESTS / "golden"
TARGETS = ("msvc-x64", "x64-sysv", "arm64-apple", "arm64-aapcs")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-goldens",
        action="store_true",
        default=False,
        help="rewrite the golden files from the current output",
    )


@pytest.fixture
def update_goldens(request: pytest.FixtureRequest) -> bool:
    return bool(request.config.getoption("--update-goldens"))


@dataclass
class CliResult:
    code: int
    stdout: str
    stderr: str


@pytest.fixture
def run_cli(
    monkeypatch: pytest.MonkeyPatch, capfdbinary: pytest.CaptureFixture[bytes]
) -> Iterator[Callable[..., CliResult]]:
    """Run ``ksygen`` in this process: ``run_cli(["cpp", ...], cwd=path, stdin="...")``."""

    def run(argv: list[str], cwd: Path | None = None, stdin: str | None = None) -> CliResult:
        if cwd is not None:
            monkeypatch.chdir(cwd)
        if stdin is not None:
            monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        capfdbinary.readouterr()
        code = main(argv)
        out, err = capfdbinary.readouterr()
        return CliResult(code, out.decode("utf-8"), err.decode("utf-8"))

    yield run


def normalize_version(text: str) -> str:
    """Goldens hold ``ksygen VERSION`` so that a version change does not rewrite them."""
    return text.replace(f"ksygen {__version__} ", "ksygen VERSION ")
