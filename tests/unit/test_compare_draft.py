from __future__ import annotations

import yaml

from ksygen import __version__
from ksygen.compare_draft import draft, is_flags
from ksygen.datafiles import load_compare_names
from ksygen.ksy_reader import read
from tests import draft_check

NAMES = load_compare_names()


def run(text: str, **kw: object) -> dict[str, object]:
    out = draft(read(text, "t.ksy"), "t.ksy", NAMES, **kw)  # type: ignore[arg-type]
    assert draft_check.problems(out, text) == []
    doc = yaml.safe_load(out)
    assert isinstance(doc, dict)
    return doc


def array_of(*fields: str, element: str = "e") -> str:
    """A template with one array of ``element`` whose fields are ``id: type`` pairs."""
    lines = ["seq:", "  - id: list", f"    type: {element}", "    repeat: eos", "types:"]
    lines += [f"  {element}:", "    seq:"]
    for spec in fields:
        name, ty = spec.split(":")
        lines += [f"      - id: {name}", f"        type: {ty}"]
    return "\n".join(lines) + "\n"


def test_is_flags() -> None:
    assert is_flags([0, 1, 2, 4])
    assert not is_flags([0, 1, 2])
    assert not is_flags([1, 2, 4, 6])
    assert not is_flags([-1, 1, 2, 4])


def test_header_and_schema_only() -> None:
    out = draft(read("seq: []\n", "t.ksy"), "save.ksy", NAMES)
    assert out == (
        f"# Draft comparison settings by ksygen {__version__} for save.ksy."
        ' Review every "guessed" line.\nschema: arcanadiff-template-compare/1\n'
    )


def test_key_field_names_in_list_order() -> None:
    doc = run(array_of("name:strz", "owner_id:u4", "tag:u1"))
    assert doc["keys"] == [{"path": "$.list[*]", "fields": ["owner_id"]}]
    doc = run(array_of("name:strz", "owner_id:u4", "id:u2"))
    assert doc["keys"] == [{"path": "$.list[*]", "fields": ["id"]}]
    assert "keys" not in run(array_of("tag:u1"))


def test_key_skips_repeated_and_unknown_fields() -> None:
    text = array_of("id:u4", "key:imported", "name:strz").replace(
        "      - id: id\n        type: u4\n",
        "      - id: id\n        type: u4\n        repeat: eos\n",
    )
    assert run(text)["keys"] == [{"path": "$.list[*]", "fields": ["name"]}]


def test_key_of_a_user_type_lists_its_values() -> None:
    text = array_of("guid:guid", "count:u2") + (
        "  guid:\n    seq:\n"
        + "".join(f"      - id: {n}\n        type: u4\n" for n in "abcd")
        + "      - id: pad_end\n        size: 4\n"
    )
    assert run(text)["keys"] == [
        {"path": "$.list[*]", "fields": ["guid.a", "guid.b", "guid.c", "guid.d"]}
    ]
    # 4 + 13 values in guid (the last type): more than 16, so no key is guessed
    many = text + "".join(f"      - id: x{i}\n        type: u1\n" for i in range(13))
    assert "keys" not in run(many)


def test_key_candidate_types() -> None:
    text = array_of("a:u4", "b:u4", element="f_guid")
    assert "keys" not in run(text)
    doc = run(text, key_types=frozenset({"f_guid"}))
    assert doc["keys"] == [{"path": "$.list[*]", "fields": ["a", "b"]}]


def test_ignore_rules() -> None:
    text = """\
seq:
  - id: saved_at
    type: u8
  - id: pad_after_saved_at
    size: 4
  - id: next
    type: u8
    -ksygen-role: pointer
  - id: vptr
    type: u8
    -ksygen-role: vptr
  - id: reserved2
    size: 8
  - id: other
    type: u4
"""
    assert run(text)["ignore"] == ["$.saved_at", "**.pad_*", "$.next", "$.vptr", "$.reserved2"]


def test_display_rules() -> None:
    text = """\
seq:
  - id: created_at
    type: u4be
  - id: updated_at
    type: s8
  - id: stamp_time
    type: u2
  - id: magic
    size: 4
  - id: crc
    type: b16
  - id: hash
    type: b1
  - id: times_at
    type: u8
    repeat: eos
  - id: perms
    type: u1
    enum: perm
  - id: kind
    type: u1
    enum: kind
enums:
  perm: {1: r, 2: w, 4: x}
  kind: {0: a, 1: b, 2: c}
"""
    assert run(text)["display"] == [
        {"path": "$.created_at", "format": "unixTime"},
        {"path": "$.crc", "format": "hex"},
        {"path": "$.times_at[*]", "format": "unixTime"},
        {"path": "$.perms", "format": "flags", "enum": "perm"},
    ]


def test_tolerance_only_when_asked() -> None:
    text = "seq:\n  - id: x\n    type: f4\n  - id: ys\n    type: f8be\n    repeat: eos\n"
    assert "tolerance" not in run(text)
    assert run(text, tolerance="0.25")["tolerance"] == [
        {"path": "$.x", "absolute": 0.25},
        {"path": "$.ys[*]", "absolute": 0.25},
    ]


def _shared(uses: int) -> str:
    lines = ["seq:"]
    lines += [f"  - id: s{i}\n    type: stamp" for i in range(uses)]
    lines += ["types:", "  stamp:", "    seq:", "      - id: saved_at", "        type: u8"]
    return "\n".join(lines) + "\n"


def test_concrete_paths_up_to_16() -> None:
    assert run(_shared(16))["ignore"] == [f"$.s{i}.saved_at" for i in range(16)]
    assert run(_shared(17))["ignore"] == ["**.saved_at"]


def _chain(types: int) -> str:
    lines = ["seq:", "  - id: n0", "    type: t1", "types:"]
    for i in range(1, types):
        lines += [f"  t{i}:", "    seq:", f"      - id: n{i}", f"        type: t{i + 1}"]
    lines += [f"  t{types}:", "    seq:", "      - id: saved_at", "        type: u8"]
    return "\n".join(lines) + "\n"


def test_concrete_paths_up_to_64_levels() -> None:
    path = "$." + ".".join(f"n{i}" for i in range(63)) + ".saved_at"
    assert run(_chain(63))["ignore"] == [path]
    assert run(_chain(64))["ignore"] == ["**.saved_at"]


def test_entries_in_depth_first_order() -> None:
    text = """\
seq:
  - id: a
    type: inner
  - id: crc
    type: u4
  - id: b
    type: inner
types:
  inner:
    seq:
      - id: saved_at
        type: u8
"""
    assert run(text)["ignore"] == ["$.a.saved_at", "$.crc", "$.b.saved_at"]


def test_one_entry_per_path() -> None:
    """A pointer and a name rule that both fall back to the same pattern give one entry."""
    lines = ["seq:"]
    for i in range(17):
        lines += [f"  - id: x{i}", "    type: one", f"  - id: y{i}", "    type: two"]
    lines += ["types:", "  one:", "    seq:", "      - id: hash", "        type: u8"]
    lines += ["        -ksygen-role: pointer", "  two:", "    seq:", "      - id: hash"]
    lines += ["        type: u8"]
    assert run("\n".join(lines) + "\n")["ignore"] == ["**.hash"]
