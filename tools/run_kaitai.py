"""Check every golden .ksy with the Kaitai Struct compiler (ksc) 0.11, then run the round trips.

Each golden in tests/golden/<case>/<target>.ksy is compiled to Python with --ksc-json-output.
Any error or warning fails the check. Then tests/harness/test_round_trip.py reads the bytes of
every bit sample with the generated parsers and compares the values.

ksc runs on Java from its own folder: set KSYGEN_KSC to the unpacked
kaitai-struct-compiler-0.11 folder, or put its bin folder on PATH. ksc is a development and CI
tool only; ksygen never depends on it or ships it. Usage:

    python tools/run_kaitai.py [--case NAME]... [--require] [--keep]

--require fails when ksc or Java is missing (instead of skipping), also in the round trips.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"
VERSION = "0.11"
MAIN_CLASS = "io.kaitai.struct.JavaMain"


@dataclass(frozen=True)
class Golden:
    case: str
    target: str
    path: Path

    @property
    def name(self) -> str:
        return f"{self.case} {self.target}"

    def spec_id(self) -> str:
        meta = yaml.safe_load(self.path.read_text(encoding="utf-8")).get("meta", {})
        return str(meta.get("id"))


@dataclass(frozen=True)
class Ksc:
    java: str
    home: Path

    def command(self, *args: str) -> list[str]:
        classpath = os.pathsep.join(str(jar) for jar in sorted((self.home / "lib").glob("*.jar")))
        return [self.java, "-cp", classpath, MAIN_CLASS, *args]


def find_ksc() -> Ksc | None:
    """ksc from KSYGEN_KSC (its folder) or from kaitai-struct-compiler on PATH."""
    java = shutil.which("java")
    if java is None:
        return None
    explicit = os.environ.get("KSYGEN_KSC")
    if explicit:
        home = Path(explicit)
    else:
        script = shutil.which("kaitai-struct-compiler")
        if script is None:
            return None
        home = Path(script).resolve().parent.parent
    if not (home / "lib").is_dir():
        return None
    return Ksc(java, home)


def goldens(cases: Iterable[str] | None = None) -> list[Golden]:
    wanted = set(cases) if cases else None
    found = []
    for path in sorted(GOLDEN.glob("*/*.ksy")):
        case = path.parent.name
        if wanted is None or case in wanted:
            found.append(Golden(case, path.stem, path))
    return found


def batches(items: list[Golden]) -> list[list[Golden]]:
    """Groups in which every meta.id is used once: ksc names its output files after the id."""
    groups: list[list[Golden]] = []
    used: list[set[str]] = []
    for item in items:
        spec_id = item.spec_id()
        for group, ids in zip(groups, used, strict=True):
            if spec_id not in ids:
                group.append(item)
                ids.add(spec_id)
                break
        else:
            groups.append([item])
            used.append({spec_id})
    return groups


def compile_python(ksc: Ksc, group: list[Golden], outdir: Path) -> dict[Path, list[str]]:
    """Compile ``group`` into ``outdir``; the problems of each file (empty when it is clean)."""
    outdir.mkdir(parents=True, exist_ok=True)
    args = ["--target", "python", "--ksc-json-output", "--outdir", str(outdir)]
    command = ksc.command(*args, *(str(g.path) for g in group))
    done = subprocess.run(command, capture_output=True, text=True, check=False, cwd=ROOT)
    problems: dict[Path, list[str]] = {g.path: [] for g in group}
    try:
        report = json.loads(done.stdout)
    except ValueError:
        message = f"ksc exit {done.returncode}: {done.stdout.strip()} {done.stderr.strip()}"
        return {g.path: [message] for g in group}
    by_path = {(ROOT / name).resolve(): result for name, result in report.items()}
    for g in group:
        result = by_path.get(g.path.resolve())
        if result is None:
            problems[g.path].append("ksc did not report on this file")
            continue
        for key in ("errors", "warnings"):
            problems[g.path].extend(f"{key[:-1]}: {json.dumps(e)}" for e in result.get(key, []))
    if done.returncode != 0 and not any(problems.values()):
        problems[group[0].path].append(f"ksc exit {done.returncode}: {done.stderr.strip()}")
    return problems


def check_version(ksc: Ksc) -> str | None:
    done = subprocess.run(ksc.command("--version"), capture_output=True, text=True, check=False)
    words = done.stdout.split()
    if done.returncode != 0 or VERSION not in words:
        return f"ksc {VERSION} is needed; found: {done.stdout.strip() or done.stderr.strip()}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", action="append", help="only this golden case (repeatable)")
    parser.add_argument("--require", action="store_true", help="fail when ksc is missing")
    parser.add_argument("--keep", action="store_true", help="keep the work folder")
    args = parser.parse_args(argv)

    ksc = find_ksc()
    if ksc is None:
        print("ksc or Java not found (set KSYGEN_KSC or put ksc on PATH)")
        return 1 if args.require else 0
    problem = check_version(ksc)
    if problem:
        print(problem)
        return 1
    print(f"ksc: {ksc.home.name}")
    items = goldens(args.case)
    if not items:
        print("no goldens")
        return 1
    work = Path(tempfile.mkdtemp(prefix="ksygen-kaitai-"))
    failed = 0
    try:
        for index, group in enumerate(batches(items)):
            problems = compile_python(ksc, group, work / f"batch{index}")
            for g in group:
                if problems[g.path]:
                    failed += 1
                    print(f"FAIL  {g.name}")
                    for line in problems[g.path]:
                        print(f"      {line}")
                else:
                    print(f"ok    {g.name}")
    finally:
        if args.keep:
            print(f"work folder: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    print(f"{len(items) - failed} passed, {failed} failed")
    if failed:
        return 1
    return round_trips(ksc, [(g.case, g.target) for g in items], require=args.require)


def round_trips(ksc: Ksc, params: list[tuple[str, str]], *, require: bool) -> int:
    test = "tests/harness/test_round_trip.py"
    ids = [f"{test}::test_round_trip[{case}-{target}]" for case, target in params]
    env = {**os.environ, "KSYGEN_KSC": str(ksc.home), "KSYGEN_REQUIRE_KSC": "1" if require else ""}
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *ids]
    print("round trips:", flush=True)
    return subprocess.run(command, cwd=ROOT, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
