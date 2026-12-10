"""Every golden template uses only the constructs that ksygen promises to write
(docs/output-format.md), so a new one cannot slip in with a golden update."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

GOLDEN = Path(__file__).parent
TEMPLATES = sorted(p.relative_to(GOLDEN).as_posix() for p in GOLDEN.rglob("*.ksy"))

TOP = {"meta", "doc", "seq", "instances", "types", "enums"}
META = {"id", "title", "ks-version", "endian", "encoding"}
TYPE = {"doc", "seq", "instances", "types", "enums", "-orig-id", "-ksygen-role"}
ITEM = {
    *("id", "type", "size", "encoding", "enum", "repeat", "repeat-expr"),
    *("doc", "-orig-id", "-ksygen-role"),
}
VALUE = {"value", "enum", "doc", "-orig-id", "-ksygen-role"}
MEMBER = (ITEM - {"id"}) | {"pos"}
ENUM_VALUE = {"id", "doc", "-orig-id"}
SCALAR = re.compile(r"[us][1248]|f[48]|b([1-9]|[1-5]\d|6[0-4])le|strz")


def check_type(node: dict[str, Any], allowed: set[str], where: str, names: set[str]) -> None:
    assert set(node) <= allowed, where
    names = names | set(node.get("types", {}))
    for item in node.get("seq", []):
        check_item(item, ITEM, f"{where}.{item['id']}", names)
    for name, item in node.get("instances", {}).items():
        if "value" in item:
            assert set(item) <= VALUE, f"{where}.{name}"
        else:
            assert item.get("pos") == 0, f"{where}.{name}"
            check_item(item, MEMBER, f"{where}.{name}", names)
    for name, values in node.get("enums", {}).items():
        for number, value in values.items():
            assert isinstance(number, int), f"{where}.{name}"
            assert isinstance(value, str) or set(value) <= ENUM_VALUE, f"{where}.{name}"
    for name, child in node.get("types", {}).items():
        check_type(child, TYPE, f"{where}.{name}", names)


def check_item(item: dict[str, Any], allowed: set[str], where: str, names: set[str]) -> None:
    assert set(item) <= allowed, where
    kind = item.get("type")
    if kind is None:
        assert "size" in item or item.get("repeat") == "eos", where
    elif not SCALAR.fullmatch(kind):
        assert kind.split("::")[0] in names, where
    assert item.get("repeat") in (None, "expr", "eos"), where
    assert (item.get("repeat") == "expr") == ("repeat-expr" in item), where


@pytest.mark.parametrize("name", TEMPLATES)
def test_only_documented_constructs(name: str) -> None:
    root = yaml.safe_load((GOLDEN / name).read_text(encoding="utf-8"))
    assert set(root["meta"]) <= META
    assert root["meta"].get("ks-version") in (None, "0.11")
    check_type(root, TOP, name, set())


def test_there_are_templates() -> None:
    assert len(TEMPLATES) >= 72
