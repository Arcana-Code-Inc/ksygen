# Installation

## Requirements

- Windows x64
- Python 3.11 or later

ksygen is tested on Windows x64 only. It is a pure Python package, and its one native dependency, `libclang`, has packages for macOS and Linux too, so it may work there.

You do not need a C++ compiler, the Kaitai Struct compiler, or any SDK.

## Install

Each version is a wheel on the [releases page](https://github.com/Arcana-Code-Inc/ksygen/releases). Install it by its address.

As a command-line tool in its own environment, with [pipx](https://pipx.pypa.io/) or [uv](https://docs.astral.sh/uv/):

```text
pipx install https://github.com/Arcana-Code-Inc/ksygen/releases/download/v0.1.0/ksygen-0.1.0-py3-none-any.whl
uv tool install https://github.com/Arcana-Code-Inc/ksygen/releases/download/v0.1.0/ksygen-0.1.0-py3-none-any.whl
```

Or into the current Python environment:

```text
pip install https://github.com/Arcana-Code-Inc/ksygen/releases/download/v0.1.0/ksygen-0.1.0-py3-none-any.whl
```

ksygen is not on PyPI, so `pip install ksygen` without the address does not install it. Its dependencies do come from PyPI.

Check it:

```text
ksygen --version
```

This prints the version of ksygen and of the libclang it loads. `python -m ksygen` runs the same command.

## libclang

ksygen reads headers with libclang. The [`libclang`](https://pypi.org/project/libclang/) package from PyPI is installed with ksygen and is used by default.

To use another one, for example the library of an LLVM installation, pass `--libclang <path>` or set the `KSYGEN_LIBCLANG` environment variable to the path of the library (`libclang.dll`, `libclang.dylib`, or `libclang.so`). If no libclang can be loaded, ksygen stops with exit code 4.

ksygen's output is tested with the default one, so use that one where templates are generated and checked.

## Upgrade and uninstall

To upgrade, install the wheel of the new version over the old one:

```text
pipx install --force <address of the new wheel>
pipx uninstall ksygen
```

The output can change between releases. After an upgrade, regenerate your templates and review the difference; the [changelog](../CHANGELOG.md) lists the changes. A project that checks its templates in CI should install a fixed version there; the address of a wheel always names one.

Apart from temporary files while it runs, ksygen writes only the files you name. It keeps no settings, no cache, and no logs, and it never uses the network.
