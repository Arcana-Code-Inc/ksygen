# Adding a source language

ksygen reads C and C++ today. Other languages with fixed struct layouts, such as C# (`[StructLayout(LayoutKind.Sequential)]`) and Rust (`#[repr(C)]`), can be added as new **front ends**. Open an issue before you start, so that we can agree on the scope.

If you have a tool that knows the layouts already, you do not need ksygen's front ends at all: a `.ksy` is plain YAML that any program can write, and `ksygen compare-draft` works on it.

## How ksygen is built

```text
header -> front end -> Module -> plan -> .ksy -> comparison settings
          frontends/   model.py  plan.py ksy_writer.py  compare_draft.py
                                 naming.py yamlout.py
```

A front end turns source code into a `Module`: records, fields with offsets and sizes, enums, and diagnostics. Everything after it works on the `Module` and does not know the language.

| Part | Does | Does not |
| --- | --- | --- |
| `frontends/<language>/` | Read the source; find offsets, sizes, and alignments; report what it cannot read | Choose names for the output, compute padding, write YAML |
| `model.py` | Define the `Module` and check that it is consistent | Depend on a language |
| `plan.py`, `naming.py` | Padding, names, the order of types, bit-fields, unions, arrays | Compute layouts |
| `ksy_writer.py`, `yamlout.py` | The text of the `.ksy` | Decide what an item is |
| `cli.py` | Options, files, exit codes | Hold layout or naming rules |

The `Module` is a part of the code, not a file format. It can change in any release.

## Steps

1. **Add the package** `src/ksygen/frontends/<language>/` with a `parse` function. It takes the front end's options and returns the `Module`, or raises `KsygenError` with diagnostics. Register it in `frontends/__init__.py`.
2. **Add the subcommand** in `cli.py`, such as `ksygen cs`. Use the same option names as `ksygen cpp` where the meaning is the same.
3. **Fill in the layout.** If a compiler or library can report offsets and sizes, use it. If not, compute them in the front end with the language's documented rules, and test them against the real compiler.
4. **Mark what is not exact.** A field that cannot be read exactly keeps its size as bytes, and gets a `Todo` with a [diagnostic code](diagnostics.md). Never leave a field out, because the fields after it would move.
5. **Add tests**: fixtures with a golden `.ksy` for each target, and a check of the layouts with the language's compiler in CI. See [CONTRIBUTING.md](../CONTRIBUTING.md#tests).
6. **Document it**: a table of how each construct is written, like the one in [Output format](output-format.md#constructs).

## Rules

- **Parsers.** A parser library must be available on PyPI under a permissive license (MIT, BSD, Apache-2.0). A new runtime dependency has to be agreed in the issue first.
- **Untrusted input.** Broken or hostile source must end in a diagnostic with exit code 2: no crash, no hang, no unbounded memory. If the parser cannot promise that, run it in a separate process with a time limit, as the C++ front end does.
- **No execution, no network.** A front end never runs the code it reads, and never opens a connection.
- **Same output everywhere.** The result must not depend on the machine, the working folder, or installed toolchains, unless an option asks for that.
- **Data, not code.** Tables of type names and sizes are data files under `src/ksygen/data/`.
