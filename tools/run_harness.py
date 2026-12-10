"""Compile the layout checks of every golden case on every target.

For each case in tests/golden/cases.yaml and each bundled target, this runs ``ksygen harness``
on a copy of the fixture, checks the static_assert source (syntax only), compiles the bit
samples to an object file, and compares the bytes of every sample with the bytes ksygen
expects (tools/object_bytes.py reads them). Nothing that is compiled is run.

- msvc-x64 with cl (found through vswhere, PATH, or the KSYGEN_CL environment variable), with
  tools/msvc_prelude.h force-included;
- the other targets with clang -target <triple> (PATH, the default LLVM folder, or KSYGEN_CLANG).

Both use the ksygen built-in headers and no system headers, so the result does not depend on
the machine. Usage:

    python tools/run_harness.py [--case NAME]... [--target NAME]... [--require] [--keep]

--require fails when a compiler is missing (instead of skipping its targets).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

from ksygen import datafiles
from ksygen.frontends.cpp import compile_commands
from ksygen.frontends.cpp.virtual_files import builtin_headers
from ksygen.limits import DEFAULT_LIMITS
from object_bytes import ObjectError, symbol_bytes

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
CASES_FILE = ROOT / "tests" / "golden" / "cases.yaml"
PRELUDE = ROOT / "tools" / "msvc_prelude.h"
TARGETS = ["msvc-x64", "x64-sysv", "arm64-apple", "arm64-aapcs"]
NL = chr(10)
INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*[<"]([^>"\r\n]+)[>"]', re.MULTILINE)


@dataclass(frozen=True)
class Case:
    name: str
    headers: list[str]
    root: str
    args: list[str]

    @property
    def is_c(self) -> bool:
        if "--std" in self.args:
            std = self.args[self.args.index("--std") + 1]
            return "++" not in std
        return False

    def include_folders(self, folder: Path) -> list[str]:
        """The include folders of the case's compilation database (its macros are written into
        the harness sources by ksygen), after a folder of empty files for the includes that the
        case's type maps stub."""
        stubs = self.write_stubbed_includes(folder)
        if "--compile-commands" not in self.args:
            return stubs
        name = self.args[self.args.index("--compile-commands") + 1]
        taken = compile_commands.load(folder / name, name, folder / self.headers[0], DEFAULT_LIMITS)
        return [*stubs, *taken.includes, *taken.system_includes]

    def write_stubbed_includes(self, folder: Path) -> list[str]:
        """ksygen reads includes that match a type map's stub-includes as empty files; the
        compilers get the same empty files from a folder next to the fixture copy."""
        maps = [
            datafiles.load_preset(value)
            if option == "--preset"
            else datafiles.load_type_map(str(folder / value))
            for option, value in zip(self.args, self.args[1:], strict=False)
            if option in ("--preset", "--map")
        ]
        if not maps:
            return []
        globs = datafiles.combine_type_maps(maps).stub_includes
        stubs = folder.with_name(folder.name + "-stubs")
        for header in sorted(folder.rglob("*.h")):
            for written in INCLUDE.findall(header.read_text(encoding="utf-8")):
                name = written.replace("\\", "/")
                if any(fnmatch.fnmatchcase(name, glob) for glob in globs):
                    path = stubs.joinpath(*name.split("/"))
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"")
        return [str(stubs)] if stubs.is_dir() else []

    def stl(self, target: str) -> datafiles.StlModel:
        """The STL model of the case's ``--stl`` option, or the target's default."""
        name = datafiles.load_target(target).stl
        if "--stl" in self.args:
            given = self.args[self.args.index("--stl") + 1]
            name = next((n for n in datafiles.STL_NAMES if n == given), name)
        return datafiles.load_stl(name)


def load_cases() -> list[Case]:
    data = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))
    return [
        Case(
            name,
            [str(h) for h in spec["headers"]],
            str(spec["root"]),
            [str(a) for a in spec.get("args", [])],
        )
        for name, spec in data.items()
    ]


def find_cl() -> Path | None:
    explicit = os.environ.get("KSYGEN_CL")
    if explicit:
        return Path(explicit)
    on_path = shutil.which("cl")
    if on_path:
        return Path(on_path)
    found = visual_studio()
    if found is None:
        return None
    version_file = found / "VC" / "Auxiliary" / "Build" / "Microsoft.VCToolsVersion.default.txt"
    if not version_file.is_file():
        return None
    version = version_file.read_text(encoding="utf-8").strip()
    cl = found / "VC" / "Tools" / "MSVC" / version / "bin" / "Hostx64" / "x64" / "cl.exe"
    return cl if cl.is_file() else None


def visual_studio() -> Path | None:
    """The newest Visual Studio with the x64 C++ tools, through vswhere."""
    program_files = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    vswhere = Path(program_files) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        return None
    query = [
        str(vswhere),
        "-latest",
        "-products",
        "*",
        "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
        "-property",
        "installationPath",
    ]
    found = subprocess.run(query, capture_output=True, text=True, check=False).stdout.strip()
    return Path(found) if found else None


def find_clang() -> Path | None:
    explicit = os.environ.get("KSYGEN_CLANG")
    if explicit:
        return Path(explicit)
    on_path = shutil.which("clang")
    if on_path:
        return Path(on_path)
    default = (
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "LLVM" / "bin" / "clang.exe"
    )
    return default if default.is_file() else None


def write_builtin_headers(work: Path, stl: datafiles.StlModel) -> Path:
    """The built-in headers with the stubs of ``stl``, written once per STL model."""
    folder = work / f"include-{datafiles.STL_FILES[stl.name]}"
    if not folder.is_dir():
        folder.mkdir(parents=True)
        for name, text in builtin_headers(stl).items():
            (folder / name).write_text(text, encoding="utf-8", newline=NL)
    return folder


def compile_command(
    target: str,
    source: Path,
    include: Path,
    case: Case,
    *,
    tools: Tools,
    root: Path,
    output: Path | None = None,
) -> list[str] | None:
    """The command that checks ``source`` (syntax only), or compiles it to ``output``."""
    if target == "msvc-x64":
        if tools.cl is None:
            return None
        language = ["/TC", "/std:c11"] if case.is_c else ["/TP", "/std:c++20", "/Zc:__cplusplus"]
        mode = ["/Zs"] if output is None else ["/c", f"/Fo{output}"]
        return [
            str(tools.cl),
            "/nologo",
            *mode,
            "/X",
            "/W0",
            *language,
            f"/FI{PRELUDE}",
            f"/I{include}",
            f"/I{root}",
            *(f"/I{folder}" for folder in case.include_folders(root)),
            str(source),
        ]
    if tools.clang is None:
        return None
    spec = datafiles.load_target(target)
    language = ["-x", "c", "-std=c11"] if case.is_c else ["-x", "c++", "-std=c++20"]
    mode = ["-fsyntax-only"] if output is None else ["-c", "-o", str(output)]
    return [
        str(tools.clang),
        "-target",
        spec.triple,
        *spec.clang_args,
        *mode,
        "-w",
        "-nostdinc",
        "-isystem",
        str(include),
        "-I",
        str(root),
        *(arg for folder in case.include_folders(root) for arg in ("-I", folder)),
        *language,
        str(source),
    ]


@dataclass(frozen=True)
class Tools:
    cl: Path | None
    clang: Path | None


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "VSLANG": "1033"}  # English messages from cl
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False, env=env)


def run_case(case: Case, target: str, work: Path, tools: Tools) -> str | None:
    """Returns None when the checks pass, "skip" without a compiler, or the error text."""
    folder = work / f"{case.name}-{target}"
    shutil.copytree(FIXTURES / case.name, folder)
    source = folder / ("harness.c" if case.is_c else "harness.cpp")
    samples = folder / "samples"
    argv = [
        sys.executable,
        "-m",
        "ksygen",
        "harness",
        *case.headers,
        "--target",
        target,
        "--root",
        case.root,
        *case.args,
        "-o",
        source.name,
        "--bit-samples",
        samples.name,
    ]
    made = run(argv, folder)
    if made.returncode != 0:
        return "ksygen harness failed:" + NL + made.stderr
    include = write_builtin_headers(work, case.stl(target))
    command = compile_command(target, source, include, case, tools=tools, root=folder)
    if command is None:
        return "skip"
    checked = run(command, folder)
    if checked.returncode != 0:
        return " ".join(command) + NL + checked.stdout + checked.stderr

    sample_source = samples / ("samples.c" if case.is_c else "samples.cpp")
    obj = samples / "samples.o"
    command = compile_command(
        target, sample_source, include, case, tools=tools, root=folder, output=obj
    )
    assert command is not None
    built = run(command, folder)
    if built.returncode != 0:
        return " ".join(command) + NL + built.stdout + built.stderr
    expected = json.loads((samples / "samples.json").read_text(encoding="utf-8"))
    data = obj.read_bytes()
    problems = []
    for sample in expected["samples"]:
        try:
            got = symbol_bytes(data, sample["symbol"], sample["size"]).hex()
        except ObjectError as exc:
            problems.append(f"{sample['type']}: {exc}")
            continue
        if got != sample["bytes"]:
            problems.append(
                f"{sample['type']}:{NL}  expected {sample['bytes']}{NL}  compiled {got}"
            )
    if problems:
        return "bit samples differ:" + NL + NL.join(problems)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--target", action="append", default=[])
    parser.add_argument("--require", action="store_true", help="fail when a compiler is missing")
    parser.add_argument("--keep", action="store_true", help="keep the work folder")
    args = parser.parse_args()

    cases = [c for c in load_cases() if not args.case or c.name in args.case]
    targets = [t for t in TARGETS if not args.target or t in args.target]
    tools = Tools(find_cl(), find_clang())
    print(f"cl: {tools.cl or 'not found'}")
    print(f"clang: {tools.clang or 'not found'}")

    work = Path(tempfile.mkdtemp(prefix="ksygen-harness-"))
    failures = skipped = passed = 0
    try:
        for case in cases:
            for target in targets:
                result = run_case(case, target, work, tools)
                if result is None:
                    passed += 1
                    print(f"ok    {case.name} {target}")
                elif result == "skip":
                    skipped += 1
                    print(f"skip  {case.name} {target} (no compiler)")
                else:
                    failures += 1
                    print(f"FAIL  {case.name} {target}\n{result}")
    finally:
        if args.keep:
            print(f"work folder: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    print(f"{passed} passed, {failures} failed, {skipped} skipped")
    if failures or (args.require and skipped):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
