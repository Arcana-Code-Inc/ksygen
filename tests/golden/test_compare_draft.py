"""Hand-written .ksy inputs -> expected comparison drafts, byte for byte (and twice)."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from tests import draft_check
from tests.conftest import FIXTURES, GOLDEN, CliResult, normalize_version

# Each input and its options; the expected draft is tests/golden/compare-draft/<name>.compare.yaml.
CASES: dict[str, list[str]] = {
    "scoped": ["--tolerance", "0.5"],
    "tree": [],
    "shared": [],
}
NOTES = {
    "scoped": [
        "scoped.ksy:18: note[skipped]: type stamp of extra is not in this file",
        "scoped.ksy:20: note[skipped]: optional_crc is not in the comparison draft: it is read"
        " only under a condition (if)",
        "scoped.ksy:23: note[skipped]: body is not in the comparison draft: its type is chosen"
        " when it is read (switch-on)",
        "scoped.ksy:28: note[skipped]: sized is not in the comparison draft: its type is computed"
        " or has parameters",
    ],
}


@pytest.mark.parametrize("name", list(CASES))
def test_compare_draft(
    name: str,
    run_cli: Callable[..., CliResult],
    tmp_path: Path,
    update_goldens: bool,
) -> None:
    shutil.copytree(FIXTURES / "ksy-input", tmp_path / "in")
    outputs = []
    for _ in range(2):
        result = run_cli(["compare-draft", f"{name}.ksy", *CASES[name]], cwd=tmp_path / "in")
        assert result.code == 0, result.stderr
        outputs.append(result.stdout)
    assert outputs[0] == outputs[1], "two runs differ"
    lines = result.stderr.splitlines()
    expected_notes = NOTES.get(name, [])
    assert len(lines) == len(expected_notes)
    for line, note in zip(lines, expected_notes, strict=True):
        assert line.startswith(note)
    ksy = (tmp_path / "in" / f"{name}.ksy").read_text(encoding="utf-8")
    assert draft_check.problems(outputs[0], ksy) == []

    text = normalize_version(outputs[0])
    golden = GOLDEN / "compare-draft" / f"{name}.compare.yaml"
    if update_goldens:
        golden.parent.mkdir(parents=True, exist_ok=True)
        golden.write_bytes(text.encode("utf-8"))
    assert golden.is_file(), f"missing golden {golden}; run pytest --update-goldens"
    assert text == golden.read_text(encoding="utf-8")
