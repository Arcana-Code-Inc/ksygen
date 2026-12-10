# Targets

A target says which compiler and CPU the program was built for. The same struct can have different offsets on different targets, so `--target` is required and has no default.

## Bundled targets

| Name | Use it for | `long` | `wchar_t` | `long double` | `char` | Bit-fields |
| --- | --- | --- | --- | --- | --- | --- |
| `msvc-x64` | Windows x64, built with MSVC or clang-cl | 4 bytes | 2 bytes (UTF-16) | 8 bytes | signed | Microsoft rules |
| `x64-sysv` | Linux and Intel macOS, built with Clang or GCC | 8 bytes | 4 bytes | 16 bytes, 80 bits used | signed | Itanium rules |
| `arm64-apple` | Apple Silicon macOS and iOS | 8 bytes | 4 bytes | 8 bytes | signed | Itanium rules |
| `arm64-aapcs` | Linux, Android, and other systems on arm64 | 8 bytes | 4 bytes | 16 bytes, 128 bits used | unsigned | Itanium rules |

- All four are little-endian and have 8-byte pointers.
- For Android, add `--stl libc++`, the standard library that the NDK uses.
- Windows on Arm follows Microsoft's rules, not those of `arm64-aapcs`. Write a [target file](#target-files) with the triple `aarch64-pc-windows-msvc`.
- `ksygen targets` lists them with their Clang triples.

Choose the target of the program that **writes** the file. If several builds write the same format, generate a template for each and compare them: equal templates mean that the format does not depend on the platform.

The console makers' compiler rules are not public, so there are no targets for consoles. Licensed developers can write a [target file](#target-files) for their own use.

## Why bit-fields matter

The compilers differ most in bit-fields:

- **Microsoft**: a bit-field is placed in a unit the size of its declared type. When the type's size changes, a new unit starts. Other members never share a unit with bit-fields.
- **Itanium** (Clang and GCC on Linux, macOS, and others): a bit-field goes to the next free bit, unless it would cross a boundary of its declared type. Bit-fields of different types, and the members after them, can share bytes.

```cpp flags.h
#include <cstdint>

struct Flags {
    uint8_t a : 4;
    uint32_t b : 4;
    uint8_t c;
};
```

```text run
ksygen cpp flags.h --target msvc-x64 --root Flags -o msvc.ksy
ksygen cpp flags.h --target x64-sysv --root Flags -o sysv.ksy
```

With `msvc-x64` the struct is 12 bytes:

```yaml msvc.ksy
seq:
  - id: a
    type: b4le
    doc: flags.h:4
  - id: pad_bits_after_a
    type: b4le
  - id: pad_after_a
    size: 3
  - id: b
    type: b4le
    doc: flags.h:5
  - id: pad_bits_after_b
    type: b4le
  - id: pad_after_b
    size: 3
  - id: c
    type: u1
    doc: flags.h:6
  - id: pad_end
    size: 3
```

With `x64-sysv` it is 4 bytes:

```yaml sysv.ksy
seq:
  - id: a
    type: b4le
    doc: flags.h:4
  - id: b
    type: b4le
    doc: flags.h:5
  - id: c
    type: u1
    doc: flags.h:6
  - id: pad_end
    size: 2
```

## Target files

A target is a small YAML file. Write one of your own for another platform, or for build options that change layouts, and pass its path to `--target`. A name that contains `/` or `\`, or ends in `.yaml` or `.yml`, is taken as a path.

This one is for a Windows program that is built with `/Zp4` (members aligned to at most 4 bytes):

```yaml zp4.yaml
schema: ksygen-target/1
name: msvc-x64-zp4
description: MSVC on Windows x64, built with /Zp4
triple: x86_64-pc-windows-msvc
clang-args: [-fms-compatibility-version=19.50, -fpack-struct=4]
stl: msvc
```

```cpp record.h
#include <cstdint>

struct Record {
    uint32_t id;
    uint64_t time;
};
```

```text run
ksygen cpp record.h --target zp4.yaml --root Record -o record.ksy
```

```yaml record.ksy
seq:
  - id: id
    type: u4
    doc: record.h:4
  - id: time
    type: u8
    doc: record.h:5
```

| Key | Meaning |
| --- | --- |
| `schema` | `ksygen-target/1`. Must be the first key |
| `name` | Lower-case letters, digits, and `-`. Written in the template's header |
| `description` | Optional |
| `triple` | The Clang target triple. It decides all sizes, alignments, and bit-field rules |
| `clang-args` | Optional. More arguments for this target: only options that start with `-f` or `-m`, and `-D` and `-U`. Options that load plug-ins are refused |
| `stl` | `msvc`, `libstdc++`, or `libc++`: whose sizes the standard library classes get, unless `--stl` is given |

Other keys are errors. The sizes of standard library classes are known for targets with 8-byte pointers only. On other targets, a struct that holds such a class is an error; describe the member some other way, for example as a byte array.

Confirm a new target with [`ksygen harness`](usage.md#check-the-layout-with-your-compiler) and the real compiler, with the build options of your program.
