"""The built-in headers: every one parses on every target, without host include paths."""

from __future__ import annotations

from pathlib import Path

import pytest

from ksygen import datafiles
from ksygen.frontends.cpp import CppOptions, parse
from ksygen.frontends.cpp.virtual_files import builtin_headers
from ksygen.model import CharTy, IntTy
from tests.conftest import TARGETS

C_HEADERS = ["stdint.h", "stddef.h", "stdbool.h", "limits.h", "float.h", "uchar.h", "wchar.h"]
CXX_HEADERS = [
    "cstdint",
    "cstddef",
    "climits",
    "cfloat",
    "cuchar",
    "cwchar",
    "cstring",
    "array",
    "utility",
    "optional",
    "string",
    "string_view",
    "vector",
    "deque",
    "list",
    "map",
    "set",
    "unordered_map",
    "unordered_set",
    "memory",
]
INTERNAL = ["__ksygen_stl.h", "__ksygen_stl_sizes.h"]

PROBE = """\
struct Probe {
    int64_t i64;
    size_t size;
    ptrdiff_t diff;
    intptr_t iptr;
    uint_least16_t least;
    wchar_t wide;
    int limits[CHAR_BIT + INT8_MAX - 134];
};
"""


def test_the_set_is_complete() -> None:
    headers = builtin_headers(datafiles.load_stl("msvc"))
    assert set(headers) == set(C_HEADERS) | set(CXX_HEADERS) | set(INTERNAL)
    assert "#define __KSYGEN_STL_SIZE_vector_bool 32" in headers["__ksygen_stl_sizes.h"]


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("lang", ["c++", "c"])
def test_every_header_parses(tmp_path: Path, target: str, lang: str) -> None:
    headers = C_HEADERS if lang == "c" else C_HEADERS + CXX_HEADERS
    text = "".join(f"#include <{h}>\n" for h in headers) + PROBE
    (tmp_path / "all.h").write_text(text, encoding="utf-8")
    options = CppOptions(
        headers=["all.h"],
        target=datafiles.load_target(target),
        root="Probe",
        std="c17" if lang == "c" else "c++17",
        cwd=tmp_path,
        source_root=tmp_path,
    )
    module = parse(options).module
    probe = next(r for r in module.records.values() if r.name in ("Probe", "struct Probe"))
    by_name = {f.name: f for f in probe.fields}
    assert by_name["i64"].ty == IntTy(8, True)
    assert by_name["size"].ty == IntTy(8, False)
    assert by_name["diff"].ty == IntTy(8, True)
    assert by_name["least"].ty == IntTy(2, False)
    wide = by_name["wide"].ty
    expected = 2 if target == "msvc-x64" else 4
    assert wide.bytes == expected  # type: ignore[union-attr]
    if lang == "c++":
        assert isinstance(wide, CharTy)
    assert by_name["limits"].dims == (1,)
