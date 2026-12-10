# Usage

## What ksygen assumes

ksygen assumes that the file holds the **in-memory image** of your structs, as `fwrite(&save, sizeof save, 1, file)` writes it. That is common for save files, pack headers, caches, and network packets of games and tools written in C and C++.

It does not fit data that is written field by field, such as Unreal Engine's `FArchive <<` and `USaveGame` files, or .NET's `BinaryWriter`. Those have no padding and no pointers, and they store counts in front of arrays. It does not fit compressed or encrypted files either, until they are unpacked.

## Write a template

You need three things: the header, the compiler target the program was built for, and the type at the start of the file (the root).

```cpp save.h
#pragma once
#include <cstdint>

struct Item {
    uint32_t id;
    uint16_t count;
};

struct SaveData {
    uint32_t magic;
    uint8_t slot;
    char name[16];
    Item items[8];
    Item *selected;
};
```

```text run
ksygen cpp save.h --target msvc-x64 --root SaveData -o save.ksy
```

- `--target` has no default, because the wrong one gives a template that looks right and reads the wrong bytes. See [Targets](targets.md).
- `--root` takes a qualified name (`game::SaveData`) when the type is in a namespace.
- Give several headers if the types are spread over files that do not include each other. `--types <type,...>` also writes types that the root does not reach, such as the entries that follow a file header.
- Without `-o`, or with `-o -`, the template goes to stdout. `-` as the header reads stdin.

## Read the warnings

ksygen writes everything it can read exactly. The rest keeps its place and size in the template, so the items after it stay at the right offsets, and is reported twice. First as a warning:

```text stderr
save.h:14:11: warning[pointer]: selected is a pointer (Item *); the value is an address in the program that wrote the data
```

And as a `TODO` comment above the item:

```yaml save.ksy
  # TODO(pointer): selected is a pointer (Item *); the value is an address in the program that wrote the data
  - id: selected
    type: u8
    doc: save.h:14; pointer
    -ksygen-role: pointer
```

Look at each `TODO` and decide. Often the item is fine as it is: a saved pointer has no meaning, and eight unread bytes do no harm. For a union, keep the member that applies. [Diagnostics](diagnostics.md) says what each code means and what to do.

If you edit the template, keep in mind that running ksygen again overwrites it. Where possible, change the input instead: a [type map](type-maps.md) can describe a type that ksygen cannot read.

## Headers that include other headers

ksygen has its own minimal versions of the standard headers (`<cstdint>`, `<array>`, `<string>`, `<vector>`, and others), so it does not need a C++ toolchain and gives the same output on every machine.

For your own headers, give the include folders and macros that the compiler gets, with `-I` and `-D`:

```text
ksygen cpp src/save.h -I include -D GAME_VERSION=3 --target msvc-x64 --root SaveData -o save.ksy
```

If the project has a compilation database, ksygen takes the include folders, the macros, and the language standard from it:

```text
ksygen cpp src/save.h --compile-commands build/compile_commands.json --target msvc-x64 --root SaveData -o save.ksy
```

An include that is not found is an error. If the header is not needed for the types you want, there are three ways on:

- `--stub-missing-includes` reads every include that is not found as an empty file, with a warning for each.
- `--preset ue5` or a [type map](type-maps.md) of your own supplies the engine types and blanks the engine's macros.
- `--system-headers` reads the standard headers of your machine instead of the built-in ones, for headers such as `<windows.h>` and `<atomic>` that ksygen does not have. The output can then depend on the machine.

The standard library of a recent Visual Studio asks for a newer Clang than the one in the `libclang` package, and stops `--system-headers` with the error `STL1000: Unexpected compiler version`. Add `-D _ALLOW_COMPILER_AND_STL_VERSION_MISMATCH`, or give a newer library with `--libclang`.

C headers are parsed as C when the standard is a C standard, for example `--std c11`.

## Check the layout with your compiler

ksygen's layouts come from libclang, which follows the target compiler's rules. To confirm a layout with the compiler that really builds the program, write a check:

```text run
ksygen harness save.h --target msvc-x64 --root SaveData -o layout_check.cpp
```

```cpp layout_check.cpp
// SaveData, save.h:9
static_assert(sizeof(SaveData) == 96, "SaveData: size");
static_assert(alignof(SaveData) == 8, "SaveData: alignment");
static_assert(offsetof(SaveData, magic) == 0, "SaveData::magic");
```

Compile it with the options your program is built with. Nothing needs to run; a wrong size or offset is a compile error:

```text
cl /nologo /std:c++17 /Zs /I. layout_check.cpp
g++ -std=c++17 -fsyntax-only -I. layout_check.cpp
clang++ -std=c++17 -fsyntax-only -I. layout_check.cpp
```

This is worth doing once for each project, because build options such as `/Zp` or `-fpack-struct` change layouts. (A [target file](targets.md#target-files) can tell ksygen about them.)

`static_assert` cannot see bit-fields. `--bit-samples <dir>` also writes a source with sample values (`samples.cpp`) and the bytes that ksygen expects for each (`samples.json`). Compile the source to an object file and compare the bytes of each `ksygen_sample_<n>`.

## Keep templates up to date

Run the same command with `--check` in CI. It writes nothing and ends with exit code 1 when the file on disk is not what ksygen would write:

```text
ksygen cpp save.h --target msvc-x64 --root SaveData -o save.ksy --check
```

A note on stderr names each file that is not up to date:

```text
note[check]: save.ksy differs from what ksygen would write
```

- The command that made a template is in its second line (`# Regenerate: …`).
- Run it from the same folder, or give `--source-root`, because paths in the output are relative to the source root.
- The comparison is byte for byte, and ksygen writes LF line endings. If Git changes line endings on your machines, add `*.ksy text eol=lf` (and `*.compare.yaml text eol=lf`) to `.gitattributes`.
- The first line names the ksygen version, so install a fixed version in CI.
- `--strict` also ends with exit code 1 when there are warnings, for projects whose types should all be readable.

## Compare files with ArcanaDiff

ArcanaDiff's Binary Template Compare shows two files side by side, field by field, through a `.ksy`. `--compare-draft` writes settings for it next to the template: which field identifies an array item, what to ignore, and how to show values.

```text run
ksygen cpp save.h --target msvc-x64 --root SaveData -o save.ksy --compare-draft
```

```yaml save.compare.yaml
keys:
  - path: $.items[*]
    fields: [id]  # guessed: the items have "id"
ignore:
  - '**.pad_*'  # padding
  - $.selected  # a pointer
```

`ksygen compare-draft <ksy>` does the same for any `.ksy`, also one that ksygen did not write. See [Comparison settings](comparison-draft.md).
