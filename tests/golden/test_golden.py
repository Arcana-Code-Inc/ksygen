"""Fixture headers -> expected .ksy and comparison draft per target, byte for byte (and twice,
for determinism). Every TODO comment has its warning, and every warning its TODO."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from tests import draft_check
from tests.conftest import FIXTURES, GOLDEN, TARGETS, CliResult, normalize_version

CASES: dict[str, dict[str, object]] = yaml.safe_load(
    (GOLDEN / "cases.yaml").read_text(encoding="utf-8")
)
PARAMS = [(case, target) for case in CASES for target in TARGETS]


def case_argv(case: str, target: str) -> tuple[list[str], str]:
    """The command line for a case and the output file name it writes."""
    spec = CASES[case]
    headers = [str(h) for h in spec["headers"]]  # type: ignore[attr-defined]
    args = [str(a) for a in spec.get("args", [])]  # type: ignore[attr-defined]
    output = str(spec.get("output", f"{case}.ksy"))
    argv = ["cpp", *headers, "--target", target, "--root", str(spec["root"]), *args, "-o", output]
    return argv, output


def check_todos(ksy: str, stderr: str) -> None:
    """The same codes and messages in the template and on stderr, with a location and an item."""
    diagnostics = [json.loads(line) for line in stderr.splitlines()]
    warnings = [d for d in diagnostics if d.get("severity") == "warning"]
    assert all({"file", "line", "item"} <= set(d) for d in warnings), warnings
    written = set(re.findall(r"# TODO\(([\w-]+)\): (.*)", ksy))
    assert written == {(d["code"], d["message"]) for d in warnings}


@pytest.mark.parametrize(("case", "target"), PARAMS, ids=[f"{c}-{t}" for c, t in PARAMS])
def test_golden(
    case: str,
    target: str,
    run_cli: Callable[..., CliResult],
    tmp_path: Path,
    update_goldens: bool,
) -> None:
    work = tmp_path / case
    shutil.copytree(FIXTURES / case, work)
    argv, output = case_argv(case, target)
    draft = output.removesuffix(".ksy") + ".compare.yaml"
    runs: list[tuple[bytes, bytes]] = []
    for _ in range(2):
        result = run_cli([*argv, "--compare-draft", "--diagnostics", "json"], cwd=work)
        assert result.code == 0, result.stderr
        runs.append(((work / output).read_bytes(), (work / draft).read_bytes()))
        (work / output).unlink()
        (work / draft).unlink()
    assert runs[0] == runs[1], "two runs differ"
    ksy, settings = (data.decode("utf-8") for data in runs[0])
    assert draft_check.problems(settings, ksy) == []
    check_todos(ksy, result.stderr)
    for data, name in zip(runs[0], (f"{target}.ksy", f"{target}.compare.yaml"), strict=True):
        text = normalize_version(data.decode("utf-8"))
        golden = GOLDEN / case / name
        if update_goldens:
            golden.parent.mkdir(parents=True, exist_ok=True)
            golden.write_bytes(text.encode("utf-8"))
        assert golden.is_file(), f"missing golden {golden}; run pytest --update-goldens"
        assert text == golden.read_text(encoding="utf-8")
