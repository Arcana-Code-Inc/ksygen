"""Check a bundled STL file against the standard library of a real compiler.

The sizes in src/ksygen/data/stl/*.yaml are assumptions that ksygen gives the size-only stubs
of its built-in headers. This compiles (syntax only, nothing is run) a source file that asserts
the size and alignment of several instantiations of every class in the file, against the
compiler's own standard library headers:

    python tools/check_stl.py --stl msvc                  (cl of the newest Visual Studio)
    python tools/check_stl.py --stl libstdc++ --compiler g++
    python tools/check_stl.py --stl libc++ --compiler "clang++ -stdlib=libc++"

The target of the compiler must have the pointer width of the STL file. MSVC is checked as a
release build (no _DEBUG, so _ITERATOR_DEBUG_LEVEL is 0).
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ksygen import datafiles
from run_harness import visual_studio

NL = chr(10)

# Instantiations checked for each class of the STL files. Every class needs at least one.
SAMPLES: dict[str, list[str]] = {
    "std::basic_string": ["std::string", "std::wstring", "std::u16string", "std::u32string"],
    "std::basic_string_view": ["std::string_view", "std::wstring_view", "std::u32string_view"],
    "std::vector": ["std::vector<int>", "std::vector<std::string>", "std::vector<Wide>"],
    "std::vector<bool>": ["std::vector<bool>"],
    "std::deque": ["std::deque<char>", "std::deque<Wide>"],
    "std::list": ["std::list<int>", "std::list<Wide>"],
    "std::map": ["std::map<int, int>", "std::map<std::string, Wide>"],
    "std::multimap": ["std::multimap<int, double>"],
    "std::set": ["std::set<int>", "std::set<std::string>"],
    "std::multiset": ["std::multiset<char>"],
    "std::unordered_map": ["std::unordered_map<int, int>", "std::unordered_map<std::string, Wide>"],
    "std::unordered_multimap": ["std::unordered_multimap<std::string, int>"],
    "std::unordered_set": ["std::unordered_set<int>", "std::unordered_set<std::string>"],
    "std::unordered_multiset": ["std::unordered_multiset<double>"],
    "std::unique_ptr": ["std::unique_ptr<int>", "std::unique_ptr<Wide[]>"],
    "std::shared_ptr": ["std::shared_ptr<int>", "std::shared_ptr<Wide>"],
    "std::weak_ptr": ["std::weak_ptr<int>", "std::weak_ptr<Wide>"],
}

HEADERS = [
    "cstddef",
    "deque",
    "list",
    "map",
    "memory",
    "set",
    "string",
    "string_view",
    "unordered_map",
    "unordered_set",
    "vector",
]

PRELUDE = """\
struct Wide { double values[8]; };

// A failed check names the compiler's value first: ksygen_equal<compiler, file>.
template <std::size_t Compiler, std::size_t File>
struct ksygen_equal {
  static_assert(Compiler == File, "the STL file differs from the compiler");
  static constexpr bool value = true;
};
template <class T, std::size_t Size, std::size_t Align>
struct ksygen_layout {
  static constexpr bool ok =
      ksygen_equal<sizeof(T), Size>::value && ksygen_equal<alignof(T), Align>::value;
};
"""


def source(stl: datafiles.StlModel) -> str:
    missing = sorted(set(stl.types) - set(SAMPLES))
    if missing:
        raise SystemExit(f"no samples for {', '.join(missing)}: add them to SAMPLES")
    lines = [f"#include <{h}>" for h in HEADERS]
    lines += ["", PRELUDE]
    for key, (size, align) in sorted(stl.types.items()):
        lines.extend(
            f'static_assert(ksygen_layout<{sample}, {size}, {align}>::ok, "{key}");'
            for sample in SAMPLES[key]
        )
    return NL.join(lines) + NL


def msvc_command(file: Path, work: Path) -> list[str]:
    """cl, inside the environment of vcvars64.bat unless one is already set up."""
    flags = f'/Zs /std:c++20 /EHsc /W0 "{file}"'
    if os.environ.get("INCLUDE") and shutil.which("cl"):
        return ["cmd", "/c", f"cl {flags}"]
    found = visual_studio()
    if found is None:
        raise SystemExit("no Visual Studio with the C++ tools was found")
    vcvars = found / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    script = work / "check.bat"
    script.write_text(
        f'@echo off{NL}call "{vcvars}" >nul || exit /b 1{NL}cl {flags}{NL}', encoding="utf-8"
    )
    return ["cmd", "/c", str(script)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stl", required=True, choices=datafiles.STL_NAMES)
    parser.add_argument(
        "--compiler", default="cl", help='"cl", or a GCC-style command (default cl)'
    )
    args = parser.parse_args()

    stl = datafiles.load_stl(args.stl)
    with tempfile.TemporaryDirectory(prefix="ksygen-stl-") as tmp:
        work = Path(tmp)
        file = work / "check_stl.cpp"
        file.write_text(source(stl), encoding="utf-8", newline=NL)
        if args.compiler == "cl":
            command = msvc_command(file, work)
        else:
            command = [*shlex.split(args.compiler), "-std=c++20", "-fsyntax-only", "-w", str(file)]
            version = subprocess.run(
                [shlex.split(args.compiler)[0], "--version"],
                capture_output=True,
                text=True,
                check=False,
            )
            print(version.stdout.splitlines()[0] if version.stdout else "unknown version")
        env = {**os.environ, "VSLANG": "1033"}  # English messages from cl
        result = subprocess.run(command, capture_output=True, text=True, check=False, env=env)
    if args.compiler == "cl":  # the banner, on stderr
        print(next((x for x in result.stderr.splitlines() if "Version" in x), "unknown version"))
    samples = sum(len(SAMPLES[key]) for key in stl.types)
    if result.returncode != 0:
        print(result.stdout + result.stderr)
        print(f"FAIL  the {stl.name} STL file differs from {args.compiler} (see above)")
        return 1
    print(f"ok    {len(stl.types)} classes, {samples} instantiations match the {stl.name} STL file")
    return 0


if __name__ == "__main__":
    sys.exit(main())
