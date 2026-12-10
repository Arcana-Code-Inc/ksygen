"""Locating and loading libclang. Imported only by the worker process."""

from __future__ import annotations

import ctypes
import os
from types import ModuleType

ENV_LIBCLANG = "KSYGEN_LIBCLANG"


class LibclangError(Exception):
    """libclang could not be loaded (exit code 4)."""


def locate(explicit: str | None) -> str | None:
    """The libclang to load: ``--libclang``, then ``KSYGEN_LIBCLANG``, else the package's."""
    if explicit:
        return explicit
    from_env = os.environ.get(ENV_LIBCLANG)
    return from_env or None


def load(path: str | None) -> tuple[ModuleType, str]:
    """Load libclang and return the bindings module and the libclang version text."""
    try:
        from clang import cindex  # noqa: PLC0415 - only the worker imports libclang
    except ImportError as exc:  # pragma: no cover - the package is a dependency
        raise LibclangError(f"the libclang Python package is not installed ({exc})") from exc
    if path is not None:
        if not os.path.isfile(path):
            raise LibclangError(f"libclang not found: {path}")
        cindex.Config.set_library_file(path)
    try:
        cindex.Index.create()
        lib = cindex.conf.lib
    except Exception as exc:
        raise LibclangError(f"libclang could not be loaded: {exc}") from exc
    return cindex, _version(cindex, lib)


def _version(cindex: ModuleType, lib: ctypes.CDLL) -> str:
    try:
        function = lib.clang_getClangVersion
        function.argtypes = []
        function.restype = cindex._CXString
        function.errcheck = cindex._CXString.from_result
        raw = function()
    except Exception:  # pragma: no cover - every libclang exports this
        return "unknown"
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return text.strip()
