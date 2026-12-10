# Command line

```text
ksygen cpp [options] <header>...         Write a .ksy from C/C++ headers
ksygen harness [options] <header>...     Write C++ sources that check the layout with a compiler
ksygen compare-draft [options] <ksy>     Write comparison settings drafted from any .ksy
ksygen targets                           List the bundled targets
ksygen presets                           List the presets
ksygen --version                         Print the versions of ksygen and libclang
ksygen --help                            Print the help; also after a command
```

Templates, settings, and sources go to files or stdout. [Diagnostics](diagnostics.md) go to stderr.

## Input: `cpp` and `harness`

| Option | Meaning |
| --- | --- |
| `<header>...` | The header files. `-` reads stdin (`cpp` only; its name in the output is `<stdin>`) |
| `--target <name or file>` | Required. A bundled target or a [target file](targets.md#target-files) |
| `--root <type>` | Required. The type at the start of the data; qualified when it is in a namespace (`game::SaveData`) |
| `--types <type,...>` | Also write these types, which the root does not reach. Repeatable |
| `-I <dir>` | An include folder. Repeatable |
| `-D <NAME[=VALUE]>` | Define a macro. Repeatable |
| `-U <NAME>` | Undefine a macro. Repeatable. Applied after every `-D` |
| `--std <standard>` | The language standard. Default: the one of the compilation database, else `c++17`. A C standard (`c11`, `c17`, …) parses the headers as C |
| `--compile-commands <file>` | Take include folders, macros, and the standard from a [compilation database](#compilation-database) |
| `--preset <name>` | A bundled [type map](type-maps.md). Repeatable |
| `--map <file>` | A type map of your own. Repeatable; maps override presets, and later maps override earlier ones |
| `--stl <msvc\|libstdc++\|libc++>` | Whose sizes the standard library classes get. Default: the target's. Not with `--system-headers` |
| `--system-headers` | Read the standard headers of this machine instead of the built-in ones. The output can then depend on the machine |
| `--stub-missing-includes` | Read includes that are not found as empty files, with a warning for each |
| `--clang-arg <arg>` | Pass an argument to libclang. Repeatable. Write `--clang-arg=-x` for an argument that starts with `-` |
| `--libclang <path>` | The libclang library to load, instead of the `libclang` package's. Also the `KSYGEN_LIBCLANG` environment variable |
| `--timeout <seconds>` | The time limit for parsing. Default: 60 |
| `--source-root <dir>` | Paths in the output are relative to this folder. Default: the current folder |

## Naming and encoding: `cpp` and `harness`

| Option | Meaning |
| --- | --- |
| `--encoding <label>` | The encoding of `char` arrays. Default: `UTF-8` |
| `--endian <le\|be>` | Override the byte order of the template. The layout stays the target's |
| `--strip-prefix <prefix>` | Remove this prefix from field names. Repeatable. Default: `m_`; giving the option replaces the default |
| `--no-strip-prefix` | Remove no prefix |
| `--id <id>` | The `meta.id` of the template. Default: the name of the root type in snake_case |

## Output

| Option | Commands | Meaning |
| --- | --- | --- |
| `-o <file>` | `cpp`, `harness`, `compare-draft` | The output file. `-`, or no `-o`, is stdout |
| `--compare-draft[=<file>]` | `cpp` | Also write [comparison settings](comparison-draft.md). Default file: the `-o` file with `.compare.yaml` in place of `.ksy`. The file must be joined with `=` |
| `--tolerance <value>` | `cpp`, `compare-draft` | Add this absolute tolerance to the settings for every float item. With `cpp`, it needs `--compare-draft` |
| `--bit-samples <dir>` | `harness` | Also write `samples.cpp` (or `samples.c`) and `samples.json`, for [checking bit-fields](usage.md#check-the-layout-with-your-compiler) |
| `--check` | `cpp`, `harness`, `compare-draft` | Write nothing. Exit code 1 if a file is missing or differs from what would be written, with a [`check`](diagnostics.md#notes) note that names it. Needs `-o` with `cpp` and `harness` |
| `--strict` | `cpp`, `harness`, `compare-draft` | Exit code 1 if there are warnings. The files are still written |
| `--diagnostics <text\|json>` | `cpp`, `harness`, `compare-draft` | The format of the diagnostics. Default: `text` |

`compare-draft` takes one `.ksy`; `-` reads stdin.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done. There may be warnings |
| 1 | `--check` found a difference, or `--strict` found a warning |
| 2 | An input problem: a parse error, a missing include, a type that is not found or has no layout, a bad data file, a limit |
| 3 | A usage error: a wrong or missing option |
| 4 | libclang could not be loaded |

## Compilation database

`--compile-commands <file>` reads a `compile_commands.json`, as CMake and other build tools write it.

- The entry used is, in this order: the one for the first header itself, one for a source file in the same folder with the same name, one for another source file in the same folder, the first entry of the file. A note names the entry.
- Only include folders, macros, and the language standard are taken (`-I`, `-isystem`, `-D`, `-U`, `-std=`, and `/I`, `/D`, `/U`, `/std:` for `cl` and `clang-cl`), also from response files (`@file`). Everything else is ignored. In particular, `--target` still decides the target.
- Options on the command line are applied after the database's.

## Determinism

The same input, options, ksygen version, and libclang version give the same bytes on every machine, as long as `--system-headers` is not used. The output holds no dates, no absolute paths, and no user or machine names.

## Limits

Headers and data files may come from anywhere, so parsing runs in a separate process with a time limit, and sizes are bounded. Past a limit, ksygen stops with a `limit` error (`parse-timeout` for the time) and writes nothing.

| Limit | Value |
| --- | --- |
| Parse time | 60 seconds (`--timeout`) |
| Size of a data file or a `.ksy` input | 1 MiB |
| Size of a compilation database | 64 MiB |
| Types reached from the root | 10,000 |
| Fields of one type | 10,000 |
| Nesting depth of types | 64 |
| Elements of one array | 2,147,483,647 |
| Values of one enum | 65,536 |
| Includes read as empty files | 256 |
| Bit samples | 64 MiB, 1,000,000 values |
