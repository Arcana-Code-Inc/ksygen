"""Clang arguments from the target, the options, and a compilation database."""

from __future__ import annotations

import re
from collections.abc import Sequence

_STD_RE = re.compile(r"^(?:c|gnu)(?:\+\+)?[0-9a-z]{2,6}$")


def valid_std(std: str) -> bool:
    return bool(_STD_RE.match(std))


def is_c_standard(std: str) -> bool:
    """``c11``, ``gnu17`` and the like parse the headers as C; ``c++17`` as C++."""
    return "++" not in std


def clang_args(
    *,
    triple: str,
    target_args: Sequence[str],
    std: str,
    includes: Sequence[str],
    system_includes: Sequence[str] = (),
    defines: Sequence[str],
    undefines: Sequence[str],
    system_headers: bool,
    extra: Sequence[str],
) -> list[str]:
    """The arguments for libclang, in a fixed order. The worker adds the built-in folder."""
    args = ["-x", "c" if is_c_standard(std) else "c++", f"-std={std}", "-target", triple]
    args.extend(target_args)
    if not system_headers:
        args.append("-nostdinc")
    for include in includes:
        args.extend(["-I", include])
    for include in system_includes:
        args.extend(["-isystem", include])
    args.extend(f"-D{d}" for d in defines)
    args.extend(f"-U{u}" for u in undefines)
    args.extend(["-w", "-ferror-limit=100", "-fno-spell-checking"])
    args.extend(extra)
    return args
