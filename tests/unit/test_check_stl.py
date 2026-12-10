"""The source that tools/check_stl.py compiles against a real standard library."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from check_stl import SAMPLES, source
from ksygen import datafiles


@pytest.mark.parametrize("name", datafiles.STL_NAMES)
def test_every_class_is_checked(name: datafiles.StlName) -> None:
    stl = datafiles.load_stl(name)
    text = source(stl)
    for key, (size, align) in stl.types.items():
        for sample in SAMPLES[key]:
            assert f"ksygen_layout<{sample}, {size}, {align}>::ok" in text
    assert "#include <unordered_set>" in text
