from __future__ import annotations

import pytest
import yaml

from ksygen.yamlout import Expr, Flow, Mapping, Number, Sequence, dump, is_plain_safe, scalar

TRICKY = [
    "on",
    "off",
    "yes",
    "no",
    "y",
    "n",
    "true",
    "True",
    "null",
    "~",
    "",
    " ",
    "0x10",
    "0o17",
    "1e3",
    "1.5",
    ".5",
    "1_000",
    "1:20",
    "-1",
    "+1",
    ".inf",
    ".nan",
    "a: b",
    "a:",
    "#x",
    "x #y",
    " leading",
    "trailing ",
    "-",
    "- x",
    "?",
    "*alias",
    "&anchor",
    "!tag",
    "'quoted'",
    '"double"',
    "it's",
    "%percent",
    "@at",
    "`tick",
    "[list]",
    "{map}",
    "a,b",
    "---",
    "...",
    "<<",
    "=",
    "2026-12-08",
    "ä",
    "名前",
    "tab\there",
    "line\nbreak",
    "bell\x07",
    "save.h:42; bool",
    "game::SaveData, save.h:7",
    "**.pad_*",
    "$.slots[*].items[*]",
    "-orig-id",
    "UTF-16LE",
]


@pytest.mark.parametrize("text", TRICKY)
def test_every_scalar_reads_back_unchanged(text: str) -> None:
    doc = Mapping().add("key", text).add(text or "empty", 1)
    loaded = yaml.safe_load(dump(doc))
    assert loaded["key"] == text
    assert (text or "empty") in loaded


@pytest.mark.parametrize("text", TRICKY)
def test_flow_items_read_back_unchanged(text: str) -> None:
    doc = Mapping().add("fields", Flow([text, "id"]))
    assert yaml.safe_load(dump(doc)) == {"fields": [text, "id"]}


@pytest.mark.parametrize(
    "text", ["on", "no", "0x10", "1e3", "~", "a: b", "#x", " leading", "名前", "0o17", "1:20"]
)
def test_ambiguous_scalars_are_quoted(text: str) -> None:
    assert not is_plain_safe(text)
    assert scalar(text).startswith(("'", '"'))


@pytest.mark.parametrize(
    "text", ["save_data", "u4", "save.h:42; bool", "-orig-id", "b3le", "$.header.saved_at"]
)
def test_simple_scalars_are_plain(text: str) -> None:
    assert scalar(text) == text


def test_expressions_are_single_quoted() -> None:
    assert scalar(Expr("x_raw >= 4 ? x_raw - 8 : x_raw")) == "'x_raw >= 4 ? x_raw - 8 : x_raw'"
    assert scalar(Expr("a")) == "'a'"


def test_numbers_and_bools() -> None:
    assert scalar(16) == "16"
    assert scalar(-1) == "-1"
    assert scalar(True) == "true"
    assert scalar(False) == "false"


def test_layout_comments_and_sequences() -> None:
    item = Mapping().add("id", "magic").add("type", "u4")
    seq = Sequence().add(item, comments=["TODO(pointer): check"])
    doc = Mapping().add("meta", Mapping().add("id", "x")).add("seq", seq)
    doc.add(
        "keys",
        Sequence().add(
            Mapping().add("path", "$.a[*]").add("fields", Flow(["id"]), trailing="guessed: x")
        ),
    )
    text = dump(doc, ["Header one", "Header two"])
    assert text == (
        "# Header one\n"
        "# Header two\n"
        "meta:\n"
        "  id: x\n"
        "seq:\n"
        "  # TODO(pointer): check\n"
        "  - id: magic\n"
        "    type: u4\n"
        "keys:\n"
        "  - path: $.a[*]\n"
        "    fields: [id]  # guessed: x\n"
    )


def test_nested_mappings_in_sequences_and_empty_nodes() -> None:
    doc = (
        Mapping()
        .add("a", Sequence().add(Mapping().add("b", Mapping().add("c", 1))))
        .add("e", Mapping())
    )
    text = dump(doc)
    assert yaml.safe_load(text) == {"a": [{"b": {"c": 1}}], "e": {}}


def test_output_is_stable() -> None:
    doc = Mapping().add("x", "on").add("y", Flow(["a", "b"]))
    assert dump(doc) == dump(doc)
    assert dump(doc).endswith("\n")
    assert "\r" not in dump(doc)


def test_comments_are_one_line() -> None:
    doc = Mapping().add("x", 1, comments=["two\nlines"])
    assert dump(doc) == "# two lines\nx: 1\n"


def test_numbers_are_plain() -> None:
    assert scalar(Number("0.001")) == "0.001"
    assert yaml.safe_load(dump(Mapping().add("absolute", Number("0.00001")))) == {"absolute": 1e-05}
