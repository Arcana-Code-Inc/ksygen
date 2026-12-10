# Changelog

Changes that users can notice, newest first. Changes of the generated output are always listed, because they show up as differences in your templates.

## 0.1.0 (2026-12-10)

The first release.

- `ksygen cpp` writes a Kaitai Struct template (`.ksy`) from C/C++ headers, with the exact layout of a chosen target: `msvc-x64`, `x64-sysv`, `arm64-apple`, `arm64-aapcs`, or a target file.
- Padding and bit-fields are written explicitly. Pointers, unions, standard library containers, and everything else that cannot be read exactly keep their size and get a `TODO` comment and a warning.
- Type maps (`--map`) and a preset for Unreal Engine 5 types (`--preset ue5`) let headers parse without the engine.
- Minimal standard headers are built in. `--compile-commands` takes include folders and macros from a compilation database.
- `ksygen harness` writes C++ sources that check a layout with your own compiler.
- `ksygen compare-draft` and `--compare-draft` draft comparison settings for ArcanaDiff's Binary Template Compare.
- `--check` (which names the files that are not up to date) and `--strict` for CI, and diagnostics as text or JSON.
