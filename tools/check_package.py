"""Check an installed ksygen: ``--version`` works and one golden case matches.

Run with the Python of the environment where the wheel is installed:

    python tools/check_package.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "tests" / "fixtures" / "spec-example"
GOLDEN = ROOT / "tests" / "golden" / "spec-example" / "msvc-x64.ksy"


def main() -> int:
    ksygen = [sys.executable, "-m", "ksygen"]
    version = subprocess.run([*ksygen, "--version"], capture_output=True, text=True, check=False)
    print(version.stdout.strip() or version.stderr.strip())
    if version.returncode != 0:
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "case"
        shutil.copytree(CASE, work)
        command = [
            *ksygen,
            "cpp",
            "save.h",
            "--target",
            "msvc-x64",
            "--root",
            "SaveData",
            "-o",
            "save_data.ksy",
        ]
        run = subprocess.run(command, cwd=work, capture_output=True, text=True, check=False)
        if run.returncode != 0:
            print(run.stderr)
            return 1
        produced = (work / "save_data.ksy").read_text(encoding="utf-8")
    first = version.stdout.split()[1]
    expected = GOLDEN.read_text(encoding="utf-8").replace("ksygen VERSION ", f"ksygen {first} ")
    if produced != expected:
        print("the spec example differs from its golden")
        return 1
    print("package check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
