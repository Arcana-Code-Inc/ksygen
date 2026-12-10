"""Round trips: the bytes of every bit sample, read with the Python parser that the Kaitai Struct
compiler generates from the golden .ksy, give back the values the sample put in.

This checks the Kaitai Struct side of each layout: bit order, padding, string termination, signed
bit-fields, enums, and union instances. It needs Java and ksc 0.11 (KSYGEN_KSC or PATH) and is
skipped without them, unless KSYGEN_REQUIRE_KSC=1."""

from __future__ import annotations

import enum
import importlib.util
import io
import json
import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from kaitaistruct import KaitaiStream

from ksygen import cli, harness_writer, plan
from ksygen.frontends.cpp.args import is_c_standard
from ksygen.model import BoolTy, CharTy, EnumRef, FloatTy, IntTy, Module, Record, RecordRef
from tests.conftest import FIXTURES, GOLDEN, TARGETS
from tests.golden.test_golden import CASES, case_argv

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import run_kaitai

KSC = run_kaitai.find_ksc()
REQUIRED = os.environ.get("KSYGEN_REQUIRE_KSC") == "1"
PARAMS = [(case, target) for case in CASES for target in TARGETS]
# An attribute (item id), a list index, or (offset, size): a little-endian integer in bytes.
Step = str | int | tuple[int, int]

pytestmark = pytest.mark.skipif(
    KSC is None and not REQUIRED, reason="Java and ksc 0.11 are needed (KSYGEN_KSC or PATH)"
)


@pytest.fixture(scope="module")
def parsers(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], Path]:
    """The Python parser generated from each golden, compiled once for the module."""
    assert KSC is not None, "Java and ksc 0.11 are needed (KSYGEN_KSC or PATH)"
    work = tmp_path_factory.mktemp("parsers")
    found: dict[tuple[str, str], Path] = {}
    for index, group in enumerate(run_kaitai.batches(run_kaitai.goldens(CASES))):
        outdir = work / f"batch{index}"
        problems = run_kaitai.compile_python(KSC, group, outdir)
        for golden in group:
            assert not problems[golden.path], (golden.name, problems[golden.path])
            found[(golden.case, golden.target)] = outdir / f"{golden.spec_id()}.py"
    return found


def class_name(type_id: str) -> str:
    """The class ksc writes for a type id (upper camel case)."""
    return "".join(part[:1].upper() + part[1:] for part in type_id.split("_"))


def load_parser(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def accessors(
    module: Module, built: plan.Plan, record: Record, prefix: str, steps: tuple[Step, ...]
) -> Iterator[tuple[str, tuple[Step, ...]]]:
    """For each value a bit sample sets in ``record``, its path in the sample (as the harness
    names it) and the way to it in the parsed object. Follows the harness's choices: the first
    member of a union, the members of unnamed records in place, at most SAMPLE_ELEMENTS
    elements of an array."""
    fields = record.fields
    if record.kind == "union":
        fields = [
            f
            for f in fields
            if f.member is not None or harness_writer._unnamed(module, record, f) is not None
        ][:1]
    for fld in fields:
        key = plan._member_key(fld, record.fields.index(fld))
        item_id = built.members[(record.id, key)]
        if fld.member is None:
            inner = harness_writer._unnamed(module, record, fld)
            if inner is not None:
                yield from accessors(module, built, inner, prefix, (*steps, item_id))
            continue
        if fld.flexible:
            continue
        name = prefix + fld.member
        for flat in range(min(fld.count, harness_writer.SAMPLE_ELEMENTS)):
            if fld.dims:
                path = name + harness_writer._subscript(fld.dims, flat)
                here: tuple[Step, ...] = (*steps, item_id, _element(fld.ty, flat))
            else:
                path, here = name, (*steps, item_id)
            if isinstance(fld.ty, RecordRef):
                inner = module.records.get(fld.ty.id)
                if inner is not None and inner.kind != "opaque":
                    yield from accessors(module, built, inner, path + ".", here)
                continue
            if isinstance(fld.ty, BoolTy | CharTy | IntTy | EnumRef | FloatTy):
                yield path, here  # the types a sample sets


def _element(ty: object, flat: int) -> Step:
    """Arrays of 4-byte characters are written as bytes (UTF-32 is not read)."""
    if isinstance(ty, CharTy) and ty.bytes > 2:
        return (flat * ty.bytes, ty.bytes)
    return flat


def read(obj: object, steps: tuple[Step, ...]) -> object:
    for step in steps:
        if isinstance(step, tuple):
            assert isinstance(obj, bytes)
            obj = int.from_bytes(obj[step[0] : step[0] + step[1]], "little")
        elif isinstance(step, int):
            obj = obj[step]  # type: ignore[index]
        else:
            obj = getattr(obj, step)
    if isinstance(obj, str):  # one character of a strz
        return ord(obj)
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, bool):
        return int(obj)
    return obj


@pytest.mark.parametrize(("case", "target"), PARAMS, ids=[f"{c}-{t}" for c, t in PARAMS])
def test_round_trip(
    case: str,
    target: str,
    parsers: dict[tuple[str, str], Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = tmp_path / case
    shutil.copytree(FIXTURES / case, work)
    monkeypatch.chdir(work)
    argv, _ = case_argv(case, target)
    parsed = cli._parse_headers(cli.build_parser().parse_args(argv))
    module = parsed.module
    built = plan.build(module, parsed.plan_options)
    source = harness_writer.Source(includes=[], c=is_c_standard(parsed.std))
    samples = json.loads(harness_writer.write_samples(module, [], source)[1])["samples"]
    golden = GOLDEN / case / f"{target}.ksy"
    assert golden.is_file()

    parser = load_parser(parsers[(case, target)], f"round_trip_{case}_{target}".replace("-", "_"))
    root_class = getattr(parser, class_name(built.meta_id))
    classes = {built.root.record_id: root_class}
    classes |= {t.record_id: getattr(root_class, class_name(t.id)) for t in built.types}

    checked = 0
    for sample in samples:
        matches = [r for r in module.records.values() if r.name == sample["type"]]
        matches = [r for r in matches if r.id in classes and r.size == sample["size"]]
        assert len(matches) == 1, f"no single record for the sample of {sample['type']}"
        record = matches[0]
        data = bytes.fromhex(sample["bytes"])
        obj = classes[record.id](KaitaiStream(io.BytesIO(data)))
        expected = {value["path"]: value["value"] for value in sample["values"]}
        paths = dict(accessors(module, built, record, "", ()))
        assert set(paths) == set(expected), sample["type"]
        for path, value in expected.items():
            got = read(obj, paths[path])
            assert got == value, (
                f"{sample['type']}.{path}: read {got!r}, the sample holds {value!r}"
            )
        checked += 1
    assert checked == len(samples)
