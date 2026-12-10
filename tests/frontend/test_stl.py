"""Standard library classes: size-only stubs from the STL models, kept as bytes."""

from __future__ import annotations

from pathlib import Path

import pytest

from ksygen import datafiles
from ksygen.diagnostics import KsygenError
from ksygen.frontends.cpp import CppOptions, parse
from ksygen.model import Module, Record, RecordRef
from tests.conftest import FIXTURES, TARGETS

HEADER = FIXTURES / "stl-containers" / "containers.h"

# The STL class of each member of Inventory and Journal.
CLASSES = {
    "name": "std::basic_string",
    "items": "std::vector",
    "unlocked": "std::vector<bool>",
    "labels": "std::map",
    "counters": "std::unordered_map",
    "held": "std::unique_ptr",
    "shared": "std::shared_ptr",
    "watched": "std::weak_ptr",
    "title": "std::basic_string",
    "tag": "std::basic_string_view",
    "queue": "std::deque",
    "recent": "std::list",
    "seen": "std::set",
    "by_kind": "std::multimap",
    "ids": "std::unordered_set",
}


def extract(header: Path, root: str, target: str, **kw: object) -> Module:
    options = CppOptions(
        headers=[header.name],
        target=datafiles.load_target(target),
        root=root,
        cwd=header.parent,
        source_root=header.parent,
        **kw,  # type: ignore[arg-type]
    )
    return parse(options).module


def member_record(module: Module, owner: str, member: str) -> Record:
    fld = next(f for f in module.records[owner].fields if f.name == member)
    assert isinstance(fld.ty, RecordRef)
    return module.records[fld.ty.id]


@pytest.mark.parametrize("target", TARGETS)
def test_sizes_come_from_the_target_stl(target: str) -> None:
    stl = datafiles.load_stl(datafiles.load_target(target).stl)
    module = extract(HEADER, "Inventory", target, types=["Journal"])
    owners = {f.name: o for o in ("Inventory", "Journal") for f in module.records[o].fields}
    for member, cls in CLASSES.items():
        record = member_record(module, owners[member], member)
        size, align = stl.types[cls]
        assert (record.kind, record.size, record.align) == ("opaque", size, align), member
        reason = record.opaque_reason
        assert reason is not None and reason.code == "stl-container"
        assert f"({size})" in reason.message and f"the {stl.name} STL model" in reason.message


def test_pair_is_laid_out_around_a_stub() -> None:
    module = extract(HEADER, "Inventory", "x64-sysv")
    pair = member_record(module, "Inventory", "named")
    assert pair.kind == "struct" and [f.name for f in pair.fields] == ["first", "second"]
    first = pair.fields[0].ty
    assert isinstance(first, RecordRef) and module.records[first.id].size == 32
    history = next(f for f in module.records["Inventory"].fields if f.name == "history")
    assert history.dims == (2,)


def test_stl_option_overrides_the_target() -> None:
    module = extract(HEADER, "Inventory", "msvc-x64", stl="libc++")
    assert member_record(module, "Inventory", "name").size == 24
    assert "libc++ STL model" in member_record(module, "Inventory", "name").opaque_reason.message  # type: ignore[union-attr]


def test_other_pointer_width_has_no_stubs(tmp_path: Path) -> None:
    target = tmp_path / "x86.yaml"
    target.write_text(
        "schema: ksygen-target/1\nname: x86-linux\ntriple: i686-pc-linux-gnu\nstl: libstdc++\n",
        encoding="utf-8",
    )
    (tmp_path / "s.h").write_text("#include <vector>\nstruct S { int n; };\n", encoding="utf-8")
    (tmp_path / "t.h").write_text(
        "#include <vector>\nstruct S { int n; };\nstruct T { std::vector<int> v; };\n",
        encoding="utf-8",
    )
    module = extract(tmp_path / "s.h", "S", str(target))  # including the header still works
    assert module.records["S"].size == 4
    with pytest.raises(KsygenError) as info:
        extract(tmp_path / "t.h", "T", str(target))
    (diag,) = info.value.diagnostics
    assert diag.code == "incomplete-type" and diag.line == 3
    assert "the libstdc++ STL model has sizes only for 64-bit pointers" in diag.message


def test_standard_library_base_keeps_the_type_as_bytes(tmp_path: Path) -> None:
    (tmp_path / "b.h").write_text(
        "#include <string>\n#include <vector>\n"
        "struct Names : std::vector<std::string> { int extra; };\n"
        "struct Root { Names names; int after; };\n",
        encoding="utf-8",
    )
    module = extract(tmp_path / "b.h", "Root", "x64-sysv")
    names = module.records["Names"]
    assert names.kind == "opaque" and names.size == 32
    assert names.opaque_reason is not None and names.opaque_reason.code == "stl-container"
    assert "a standard library class" in names.opaque_reason.message
