from __future__ import annotations

import pytest

from ksygen.diagnostics import KsygenError
from ksygen.ksy_reader import find_enum, find_type, read

TEXT = """\
meta:
  id: outer
seq:
  - id: head
    type: header
  - id: tail
    type: header::trailer
  - id: values
    type: u4be
    repeat: eos
  - id: raw
    size: 4
types:
  header:
    seq:
      - id: kind
        type: u1
        enum: kind
      - id: mode
        type: u1
        enum: header::mode
    types:
      trailer:
        seq:
          - id: back
            type: header
    enums:
      mode:
        0x1: a
        0x2: b
enums:
  kind:
    0: none
"""


def test_types_items_and_scopes() -> None:
    root = read(TEXT, "t.ksy").root
    head, tail, values, raw = root.seq
    header = root.types["header"]
    trailer = header.types["trailer"]
    assert head.user_type is header and tail.user_type is trailer
    assert trailer.seq[0].user_type is header  # found in an enclosing type
    assert (values.kind, values.repeated, values.unsigned_4_or_8) == ("int", True, True)
    assert (raw.kind, raw.type_name) == ("bytes", None)
    assert find_type(trailer, "header::trailer") is trailer
    assert find_type(root, "nothing") is None
    kind = find_enum(header, "kind")
    mode = find_enum(root, "header::mode")
    assert kind is not None and kind.qualified == "kind"
    assert mode is not None and (mode.qualified, mode.values) == ("header::mode", (1, 2))
    assert trailer.path == ("header", "trailer")


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("u8le", "int"),
        ("s2", "int"),
        ("f8be", "float"),
        ("b1", "bool"),
        ("b12le", "int"),
        ("strz", "str"),
        ("str", "str"),
        ("item", "user"),
    ],
)
def test_item_kinds(name: str, kind: str) -> None:
    root = read(f"seq:\n  - id: a\n    type: {name}\n", "t.ksy").root
    assert root.seq[0].kind == kind


def test_skipped_items_get_notes() -> None:
    text = """\
seq:
  - id: a
    type: u1
    if: false
  - id: b
    type: {switch-on: a, cases: {}}
  - id: c
    type: block(1)
  - type: u1
  - id: Bad
    type: u1
  - id: d
    type: imported
  - id: e
    type: u1
"""
    spec = read(text, "t.ksy")
    assert [item.id for item in spec.root.seq] == ["d", "e"]
    assert spec.root.seq[0].user_type is None
    assert [(n.code, n.line) for n in spec.notes] == [
        ("skipped", 2),
        ("skipped", 5),
        ("skipped", 7),
        ("skipped", 9),
        ("skipped", 10),
        ("skipped", 12),
    ]
    assert "imports are not read" in spec.notes[-1].message


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("- a\n", "parse"),
        ("seq: 3\n", "parse"),
        ("types: [a]\n", "parse"),
        ("seq:\n  - 3\n", "parse"),
        ("a: &x 1\nb: *x\n", "parse"),
        ("a: [\n", "parse"),
        ("", "parse"),
        ("a: " + "[" * 70 + "]" * 70 + "\n", "limit"),
        ("#" * (1024 * 1024) + "\n", "limit"),
    ],
)
def test_not_a_template(text: str, code: str) -> None:
    with pytest.raises(KsygenError) as info:
        read(text, "t.ksy")
    assert [d.code for d in info.value.diagnostics] == [code]
    assert info.value.exit_code == 2
