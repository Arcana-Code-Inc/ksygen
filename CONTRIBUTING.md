# Contributing to ksygen

Thank you for helping. Bug reports, small fixes, type-map corrections, and new front ends are all welcome.

## Report a problem

Open an issue with:

- the output of `ksygen --version`;
- the command line;
- the smallest header that shows the problem, written by you. Please do not paste code that you may not publish, such as engine or SDK headers;
- what you expected, for example the `sizeof` and `offsetof` values from your compiler.

If a layout is wrong, `ksygen harness` shows it best: compile its output with your compiler and send the failed `static_assert` lines.

## Propose a change

For anything larger than a small fix, open an issue first. These need an agreement before the work starts: a new command or option, a change of the `.ksy` output, a new runtime dependency, and a new source language ([Adding a source language](docs/adding-a-language.md)).

Pull requests are merged with **squash merge**: each becomes one commit, with you as its author. Keep a pull request to one change, and give it a title that can be the commit message. Your contribution is published under the [MIT license](LICENSE).

## Set up

You need Python 3.11 or later, on Windows x64 if possible.

```text
git clone https://github.com/Arcana-Code-Inc/ksygen
cd ksygen
python -m venv .venv
.venv\Scripts\activate
python -m pip install -e ".[dev]"
```

Run these before you push. CI runs them too, on Python 3.11 and the newest Python:

```text
ruff check .
ruff format --check .
mypy --strict src tests
pytest
```

## Tests

| Folder | What it tests |
| --- | --- |
| `tests/unit/` | Single modules |
| `tests/frontend/` | Reading headers with libclang |
| `tests/golden/` | Each fixture's `.ksy` and comparison settings on every target, byte for byte |
| `tests/cli/` | Options, exit codes, `--check`, and that the output is the same from every folder |
| `tests/harness/` | Round trips: sample data read back through the Kaitai Struct compiler's parsers |
| `tests/hostile/` | Broken and oversized input |
| `tests/docs/` | The examples, options, and codes in the documentation |

**Fixtures** are small headers in `tests/fixtures/<name>/`.

- Write them yourself. Do not copy code from engines, SDKs, other projects, or Kaitai Struct's format gallery, and do not add files from games.
- Each folder has a `SOURCE.md` that says who wrote it: "Written for ksygen by &lt;your name&gt;."
- List a new fixture in `tests/golden/cases.yaml`.

**Golden files** are written by `pytest --update-goldens`. Read the difference before you commit it: every changed line is a change for users.

A change of how a construct is laid out needs a fixture that shows it on all four targets.

Two more checks need other tools. CI runs both, so you can leave them to it:

- `python tools/run_harness.py` compiles the layout checks of every fixture with MSVC and Clang. Without `--require`, it skips a compiler that is not installed.
- `python tools/run_kaitai.py` compiles every golden with the [Kaitai Struct compiler](https://kaitai.io/) 0.11 and runs the round trips. It needs Java. The compiler is a tool for development only and is never shipped with ksygen.

## Rules for the code

- **Layouts come from libclang.** Never compute an offset, a size, or an alignment from a table in ksygen.
- **Type names, sizes, and name lists are data**, in `src/ksygen/data/`, not code.
- **Nothing is dropped silently.** What cannot be read exactly keeps its size in the template and gets a warning.
- **The output is deterministic**: no dates, no absolute paths, nothing that depends on the machine.
- **No network access and no running of user code.**
- The only runtime dependencies are `libclang` and `PyYAML`.
- When behavior changes, change the pages in `docs/` and add a line to [CHANGELOG.md](CHANGELOG.md).

## Rules for the text

Documentation, comments, and commit messages are in English. They describe what ksygen does and do not name other compare or binary-editing products. Names that readers need are fine: Kaitai Struct, ArcanaDiff, compilers, engines, and build tools.
