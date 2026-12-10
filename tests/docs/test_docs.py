"""The documentation matches the tool: examples, options, codes, presets, limits, and links.

A fenced code block takes part in the examples through the words after its language:

    ```cpp save.h      a file. Before a command has written it, the block is an input; after that,
                       the block must be a part of what the command wrote
    ```text run        commands: every line is run, in a folder that the page's blocks share
    ```text stderr     lines that the last commands wrote to stderr

All other blocks are only text."""

from __future__ import annotations

import argparse
import re
import shlex
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from ksygen import __version__, cli, datafiles
from ksygen.diagnostics import CODES
from ksygen.frontends.cpp.virtual_files import builtin_headers
from ksygen.limits import DEFAULT_LIMITS, MIB
from tests.conftest import CliResult, normalize_version

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
PAGES = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "CHANGELOG.md", *DOCS.glob("*.md")]
REPOSITORY = "https://github.com/Arcana-Code-Inc/ksygen/blob/main/"
NL = chr(10)

_FENCE = re.compile(r"^```(.*)$")
_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_VERSION = re.compile(r"ksygen \d+\.\d+\.\d+\S* ")


def page_id(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@dataclass(frozen=True)
class Block:
    line: int
    words: list[str]  # the language and the words after it
    text: str


def blocks(path: Path) -> Iterator[Block]:
    start, words, lines = 0, None, []
    for number, line in enumerate(read(path).splitlines(), 1):
        fence = _FENCE.match(line)
        if fence is None:
            lines.append(line)
        elif words is None:
            start, words, lines = number, fence[1].split(), []
        else:
            yield Block(start, words, NL.join(lines) + NL)
            words = None
    assert words is None, f"{page_id(path)}:{start}: the block has no end"


def prose(path: Path) -> str:
    """The page without its code blocks."""
    result, inside = [], False
    for line in read(path).splitlines():
        if _FENCE.match(line):
            inside = not inside
        elif not inside:
            result.append(line)
    return NL.join(result)


def table(path: Path, heading: str) -> list[list[str]]:
    """The cells of the first table after a heading, without the header rows."""
    after = read(path).split(f"{NL}{heading}{NL}", 1)
    assert len(after) == 2, f"{page_id(path)} has no heading {heading!r}"
    rows = []
    for line in after[1].splitlines():
        if line.startswith("|"):
            cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
            rows.append([cell.strip().replace("\\|", "|") for cell in cells])
        elif rows:
            break
    return rows[2:]


# ---------------------------------------------------------------------------
# Examples

EXAMPLES = [p for p in PAGES if any(b.words[1:] == ["run"] for b in blocks(p))]


def test_pages_with_examples() -> None:
    assert {"README.md", "docs/usage.md", "docs/targets.md", "docs/type-maps.md"} <= {
        page_id(p) for p in EXAMPLES
    }


@pytest.mark.parametrize("path", EXAMPLES, ids=page_id)
def test_examples(path: Path, run_cli: Callable[..., CliResult], tmp_path: Path) -> None:
    inputs: set[str] = set()
    stderr = ""
    compared = 0
    for block in blocks(path):
        place = f"{page_id(path)}:{block.line}"
        if len(block.words) != 2:
            continue
        name = block.words[1]
        if name == "run":
            stderr = ""
            for line in block.text.splitlines():
                program, *argv = shlex.split(line)
                assert program == "ksygen", place
                result = run_cli(argv, cwd=tmp_path)
                assert result.code == 0, f"{place}: {result.stderr}"
                stderr += result.stderr
        elif name == "stderr":
            assert block.text in stderr, f"{place}: not in the output:{NL}{stderr}"
            compared += 1
        elif name in inputs or not (tmp_path / name).exists():
            (tmp_path / name).write_text(block.text, encoding="utf-8", newline=NL)
            inputs.add(name)
        else:
            written = normalize_version(read(tmp_path / name))
            shown = _VERSION.sub("ksygen VERSION ", block.text)
            assert NL + shown in NL + written, f"{place}: {name} is now:{NL}{written}"
            compared += 1
    assert compared > 0, f"{page_id(path)} compares nothing"


def test_commands_name_real_options() -> None:
    """Also in the blocks that are only text."""
    known = {o for options in all_options().values() for o in options}
    for path in PAGES:
        for block in blocks(path):
            for line in block.text.splitlines():
                if line.startswith("ksygen ") and block.words[0] == "text":
                    for option in re.findall(r"(?<!\S)(--?[A-Za-z][a-z-]*)", line):
                        assert option in known, f"{page_id(path)}:{block.line}: {option}"


# ---------------------------------------------------------------------------
# References


def all_options() -> dict[str, dict[str, argparse.Action]]:
    """The options of each command, by name."""
    parser = cli.build_parser()
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    found = {"": parser, **commands.choices}
    return {
        name: {option: action for action in p._actions for option in action.option_strings}
        for name, p in found.items()
    }


def documented_options(heading: str) -> dict[str, list[str]]:
    """Option name -> its row, for one table of the command-line page."""
    result = {}
    for row in table(DOCS / "command-line.md", heading):
        match = re.match(r"`(--?[A-Za-z][a-z-]*)", row[0])
        if match:
            result[match[1]] = row
    return result


def test_every_option_is_documented() -> None:
    options = all_options()
    both = set(documented_options("## Input: `cpp` and `harness`"))
    both |= set(documented_options("## Naming and encoding: `cpp` and `harness`"))
    output = documented_options("## Output")
    for command in ("cpp", "harness", "compare-draft"):
        listed = {o for o, row in output.items() if f"`{command}`" in row[1]}
        if command != "compare-draft":
            listed |= both
        assert listed == set(options[command]) - {"-h", "--help"}, command
    page = read(DOCS / "command-line.md")
    for command in options:
        assert f"ksygen {command}" in page


def test_every_code_is_documented() -> None:
    page = DOCS / "diagnostics.md"
    found = {}
    for severity, heading in (
        ("warning", "## Warnings"),
        ("error", "## Errors"),
        ("note", "## Notes"),
    ):
        for row in table(page, heading):
            found[row[0].strip("`")] = severity
    assert found == CODES


def test_exit_codes() -> None:
    rows = table(DOCS / "command-line.md", "## Exit codes")
    assert [row[0] for row in rows] == ["0", "1", "2", "3", "4"]


def test_limits() -> None:
    limits = {row[0]: row[1] for row in table(DOCS / "command-line.md", "## Limits")}
    d = DEFAULT_LIMITS
    assert d.data_file_bytes == d.ksy_bytes
    assert limits == {
        "Parse time": f"{d.timeout_seconds:.0f} seconds (`--timeout`)",
        "Size of a data file or a `.ksy` input": f"{d.ksy_bytes // MIB} MiB",
        "Size of a compilation database": f"{d.compile_commands_bytes // MIB} MiB",
        "Types reached from the root": f"{d.records:,}",
        "Fields of one type": f"{d.fields_per_record:,}",
        "Nesting depth of types": str(d.nesting_depth),
        "Elements of one array": f"{d.array_elements:,}",
        "Values of one enum": f"{d.enumerators:,}",
        "Includes read as empty files": str(d.stubbed_includes),
        "Bit samples": f"{d.sample_bytes // MIB} MiB, {d.sample_members:,} values",
    }


def test_targets() -> None:
    rows = table(DOCS / "targets.md", "## Bundled targets")
    assert [row[0].strip("`") for row in rows] == datafiles.bundled_target_names()
    assert "`" + "`, `".join(datafiles.bundled_target_names()) + "`" in read(ROOT / "README.md")


def test_builtin_headers() -> None:
    section = read(DOCS / "type-maps.md").split(f"{NL}## The standard library{NL}")[1]
    listed = re.findall(r"`([^`]+)`", "".join(re.findall(r"^- C.*$", section, re.MULTILINE)))
    headers = builtin_headers(datafiles.load_stl("msvc"))
    assert sorted(listed) == sorted(name for name in headers if not name.startswith("__"))


def test_ue5_preset() -> None:
    """The table lists every type of the preset with its size and alignment."""
    preset = datafiles.load_preset("ue5")
    documented: dict[str, tuple[int, int] | None] = {}
    for row in table(DOCS / "type-maps.md", "## Unreal Engine 5: `--preset ue5`"):
        names = [n.split("<")[0] for n in re.findall(r"`([^`]+)`", row[0])]
        sizes = [(int(s), int(a)) for s, a in re.findall(r"(\d+) / (\d+)", row[2])]
        for index, name in enumerate(names):
            documented[name] = sizes[min(index, len(sizes) - 1)] if sizes else None
    for bits in ("16", "32"):  # the row says int8 ... int64
        documented[f"int{bits}"] = documented[f"uint{bits}"] = None
    actual = {
        name: None if entry.size is None else (entry.size, entry.align)
        for name, entry in preset.types.items()
    }
    assert documented == actual


# ---------------------------------------------------------------------------
# Links


def anchors(path: Path) -> set[str]:
    """The anchors that GitHub gives the headings of a page."""
    found = set()
    for heading in re.findall(r"^#+ (.+)$", prose(path), re.MULTILINE):
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).lower()
        found.add(re.sub(r"[^\w\- ]", "", text).replace(" ", "-"))
    return found


@pytest.mark.parametrize("path", PAGES, ids=page_id)
def test_links(path: Path) -> None:
    for link in _LINK.findall(prose(path)):
        local = link.removeprefix(REPOSITORY)
        if local == link and "://" in link:
            assert link.startswith("https://"), link
            continue
        if path.name == "README.md" and path.parent == ROOT:
            # The package's metadata holds this file, and relative links do not work there.
            assert local != link, f"README.md: {link} is relative"
        name, _, anchor = local.partition("#")
        base = ROOT if local != link else path.parent
        target = (base / name).resolve() if name else path
        assert target.is_file(), f"{page_id(path)}: {link}"
        if anchor:
            assert anchor in anchors(target), f"{page_id(path)}: {link}"


def test_index_lists_every_page() -> None:
    index = read(DOCS / "README.md")
    for path in DOCS.glob("*.md"):
        if path.name != "README.md":
            assert f"({path.name})" in index


def test_install_addresses() -> None:
    """They name the newest release, or before the first one, the version it will have."""
    changelog = read(ROOT / "CHANGELOG.md")
    versions = re.findall(r"^## (\S+) \((.*)\)$", changelog, re.MULTILINE)
    released = [version for version, date in versions if date != "not released yet"]
    version = released[0] if released else versions[-1][0]
    wheel = f"v{version}/ksygen-{version}-py3-none-any.whl"
    for path, count in ((ROOT / "README.md", 1), (DOCS / "installation.md", 3)):
        found = re.findall(r"install https://\S+/releases/download/(\S+)", read(path))
        assert found == [wheel] * count, page_id(path)


def test_changelog_has_this_version() -> None:
    release = __version__.split(".dev")[0]
    assert f"{NL}## {release} " in read(ROOT / "CHANGELOG.md")
