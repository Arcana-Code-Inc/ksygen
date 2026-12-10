# Diagnostics

Diagnostics go to stderr. Errors stop ksygen with exit code 2 (4 for `libclang`), and nothing is written. Warnings and notes do not change the exit code, except warnings with `--strict`.

## Format

As text (the default), one diagnostic per line; the location is left out when there is none:

```text
<file>:<line>:<column>: <severity>[<code>]: <message>
```

With `--diagnostics json`, one JSON object per line. `file`, `line`, `column`, and `item` (the item in the template) are there when known. The last line is a summary:

```json
{"severity": "warning", "code": "pointer", "message": "selected is a pointer (Item *); the value is an address in the program that wrote the data", "file": "save.h", "line": 14, "column": 11, "item": "save_data.selected"}
{"summary": {"errors": 0, "warnings": 1, "notes": 0}}
```

A warning about an item is also a comment above it in the template: `# TODO(<code>): <message>`.

Usage errors (exit code 3) are one line of plain text in both formats.

## Warnings

ksygen wrote the template, but it could not read something exactly, or something needs your eyes.

| Code | Meaning | What to do |
| --- | --- | --- |
| `pointer` | A pointer or a reference. The value in the file is an address in the program that wrote it. Pointers to members are kept as bytes | Usually nothing. If the program replaces pointers with offsets or indexes before writing, describe the value yourself |
| `virtual` | The type has virtual functions, so it starts with the address of a table (`vptr`) | Nothing. Check that objects of this type are really written as memory |
| `union` | All members are written, each at the start of the union | Keep the member that applies, or choose it with `switch-on` from another field |
| `inheritance` | A type with a virtual base class, or with more than one base class that has data, is kept as bytes | Describe the type by hand if you need its fields |
| `flexible-array` | An array without a length at the end of a struct. It is read to the end of the data | Replace `repeat: eos` with `repeat: expr` and the field that holds the count |
| `stl-container` | A standard library class, kept as bytes. Its elements are elsewhere in memory, not in the file. For `std::optional`, the value is meaningless when `has_value` is 0 | Nothing, or fix the program: a struct with such a member cannot be read back from a file. The size depends on the library; see [`--stl`](type-maps.md#the-standard-library) |
| `opaque` | A type that a type map declares as bytes | Nothing, or describe its fields in the [type map](type-maps.md) |
| `map-warn` | A type map has a warning for this type | Read the message |
| `long-double` | A `long double` of 16 bytes, kept as bytes. Kaitai Struct has no such type | Nothing |
| `wchar-utf32` | An array of 4-byte characters (`char32_t`, or `wchar_t` outside Windows), kept as bytes | Nothing |
| `unsupported-type` | A type that ksygen does not read, such as `__int128`, `_BitInt`, or a vector type, kept as bytes | Nothing, or read the bytes as you need them |
| `enum-alias` | Two names of an enum have the same value. Kaitai Struct allows one, so the first is used | Choose the other name if it fits better |
| `endian-bits` | `--endian be` with bit-fields, which keep the target's bit order | Check the bit-fields against real data |
| `large-repeat` | An array of more than 1,000,000 items. ArcanaDiff reads at most that many items of one array. The Kaitai Struct compiler has no such limit | Nothing, if you do not compare such files in ArcanaDiff. Otherwise read the array as bytes (`size`) |
| `stub-include` | `--stub-missing-includes` read an include as an empty file | Check that the types you need do not depend on it |
| `path` | A file is on another drive than the source root, so only its name is written | Give a `--source-root` on the same drive |

## Errors

| Code | Meaning | What to do |
| --- | --- | --- |
| `parse` | libclang found an error in the headers, or the `.ksy` given to `compare-draft` is not a template | Read the message. Often a macro (`-D`), an include folder (`-I`), or the language standard (`--std`) is missing |
| `missing-include` | An `#include` was not found | See [Headers that include other headers](usage.md#headers-that-include-other-headers) |
| `root-not-found` | The type given to `--root` or `--types` is not defined in the headers | Check the spelling and the namespace (`game::SaveData`) |
| `unknown-type` | A type used by the root is not declared, often because its header was read as an empty file | Declare it in a [type map](type-maps.md), or supply the header |
| `incomplete-type` | A type is declared but not defined, so it has no layout | Include the header that defines it |
| `data-file` | A target file, a type map, or a compilation database is wrong, or a file cannot be read or written | The message names the line |
| `limit` | The input passes one of the [limits](command-line.md#limits) | Choose a smaller root, or split the input |
| `parse-timeout` | Parsing took longer than `--timeout` | Give more time, or include less |
| `parser-crash` | The parser process ended unexpectedly | Try another libclang (`--libclang`), and please report it with a small header |
| `libclang` | libclang could not be loaded (exit code 4) | See [libclang](installation.md#libclang) |
| `internal` | A bug in ksygen | Please report it with a small header |

## Notes

| Code | Meaning |
| --- | --- |
| `libclang-version` | The libclang that read the headers |
| `compile-commands` | The entry of the compilation database that was used |
| `skipped` | `compare-draft` left out an item that it cannot follow, for example one behind `if` or `switch-on` |
| `check` | `--check` found that this output file is missing, cannot be read, or is not what ksygen would write (exit code 1). Run the command without `--check` to update it |
