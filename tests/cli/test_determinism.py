"""Determinism: the same input gives the same bytes from any working folder, with any spelling of
the paths, and with any hash seed; no output holds an absolute path, a home folder, a backslash
path, or a date."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import FIXTURES, GOLDEN, CliResult
from tests.golden.test_golden import CASES

Run = Callable[..., CliResult]
TARGET = "msvc-x64"
PATH_OPTIONS = ("--map", "--compile-commands", "-I")


def argv_for(case: str, command: str, prefix: str, source_root: str | None) -> list[str]:
    """The case's command line with every path written as ``prefix + path``."""
    spec = CASES[case]
    args = [str(a) for a in spec.get("args", [])]  # type: ignore[attr-defined]
    for index in range(len(args) - 1):
        if args[index] in PATH_OPTIONS:
            args[index + 1] = prefix + args[index + 1]
    headers = [prefix + str(h) for h in spec["headers"]]  # type: ignore[attr-defined]
    argv = [command, *headers, "--target", TARGET, "--root", str(spec["root"]), *args]
    if command == "cpp":
        argv += ["-o", prefix + "out.ksy", "--compare-draft"]
    else:
        argv += ["-o", prefix + "checks.cpp", "--bit-samples", prefix + "samples"]
    if source_root is not None:
        argv += ["--source-root", source_root]
    return argv


OUTPUTS = {
    "cpp": ["out.ksy", "out.compare.yaml"],
    "harness": ["checks.cpp", "samples/samples.cpp", "samples/samples.c", "samples/samples.json"],
}


def outputs(folder: Path, command: str) -> dict[str, bytes]:
    found = {name: folder / name for name in OUTPUTS[command]}
    result = {name: path.read_bytes() for name, path in found.items() if path.is_file()}
    for path in found.values():
        path.unlink(missing_ok=True)
    return result


@pytest.mark.parametrize("command", ["cpp", "harness"])
@pytest.mark.parametrize("case", list(CASES))
def test_same_bytes_from_any_folder_and_spelling(
    run_cli: Run, tmp_path: Path, case: str, command: str
) -> None:
    work = tmp_path / "project" / case
    shutil.copytree(FIXTURES / case, work)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    spellings = [
        (work, "", None),  # in the project folder
        (work.parent, f"{case}/", case),  # from its parent, with a relative source root
        (elsewhere, f"{work}{os.sep}", str(work)),  # from another folder, absolute paths
        (work, f".{os.sep}", f".{os.sep}"),  # backslashes and ./ on Windows
    ]
    results = []
    for cwd, prefix, source_root in spellings:
        result = run_cli(argv_for(case, command, prefix, source_root), cwd=cwd)
        assert result.code == 0, result.stderr
        results.append(outputs(work, command))
    assert results[0], "no output was written"
    for other in results[1:]:
        assert other == results[0]
    for name, data in results[2].items():  # the run with absolute paths
        assert host_details(data.decode("utf-8")) == [], name


def host_details(text: str) -> list[str]:
    """Absolute paths, home folders, user names, backslash paths, and dates in an output."""
    home = Path.home()
    today = datetime.date.today()
    found = re.findall(r"\b[A-Za-z]:[\\/]", text)
    found += re.findall(r"[\w.-]+\\[\w.-]+\.(?:h|hpp|ksy|yaml|json|cpp|c)\b", text)
    found += re.findall(r"\b(?:19|20)\d\d-[01]\d-[0-3]\d\b|\b[0-2]\d:[0-5]\d:[0-5]\d\b", text)
    for needle in (str(home), home.as_posix(), today.strftime("%Y/%m/%d")):
        if needle in text:
            found.append(needle)
    if len(home.name) >= 3 and re.search(rf"\b{re.escape(home.name)}\b", text, re.IGNORECASE):
        found.append(home.name)
    return found


def test_host_details_are_found() -> None:
    bs = chr(92)
    samples = [f"C:{bs}x", "D:/x", f"inc{bs}save.h", "2026-12-08", "12:30:59", str(Path.home())]
    for sample in samples:
        assert host_details(f"doc: {sample} here") != [], sample
    assert host_details("doc: save.h:8; repeat-expr: 3; '**.pad_*'") == []


def test_goldens_hold_no_host_details() -> None:
    files = sorted(GOLDEN.rglob("*.ksy")) + sorted(GOLDEN.rglob("*.compare.yaml"))
    assert len(files) > 100
    for path in files:
        assert host_details(path.read_text(encoding="utf-8")) == [], path


SCRIPT = """\
import hashlib, json, os, shutil, sys
from pathlib import Path
from ksygen.cli import main
from tests.conftest import normalize_version
from tests.golden.test_golden import CASES, case_argv

work, fixtures = Path(sys.argv[1]), Path(sys.argv[2])
digests = {}
for case in CASES:
    folder = work / case
    shutil.copytree(fixtures / case, folder)
    os.chdir(folder)
    argv, output = case_argv(case, "x64-sysv")
    if main([*argv, "--compare-draft"]) != 0:
        sys.exit(f"{case} failed")
    draft = output.removesuffix(".ksy") + ".compare.yaml"
    for name, golden in ((output, "x64-sysv.ksy"), (draft, "x64-sysv.compare.yaml")):
        text = normalize_version((folder / name).read_text(encoding="utf-8"))
        digests[f"{case}/{golden}"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
print(json.dumps(digests, sort_keys=True))
"""


def test_same_bytes_with_any_hash_seed(tmp_path: Path) -> None:
    """Set and dict order must not reach the output: the cases under two hash seeds."""
    root = Path(__file__).resolve().parents[2]
    results = []
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(root)}
        folder = tmp_path / f"seed{seed}"
        folder.mkdir()
        done = subprocess.run(
            [sys.executable, "-c", SCRIPT, str(folder), str(FIXTURES)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=600,
        )
        assert done.returncode == 0, done.stderr[-2000:]
        results.append(json.loads(done.stdout.splitlines()[-1]))
    goldens = {
        name: hashlib.sha256((GOLDEN / name).read_bytes()).hexdigest() for name in results[0]
    }
    assert len(goldens) == 2 * len(CASES)
    assert results[0] == results[1] == goldens
