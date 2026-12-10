from __future__ import annotations

import json

import pytest

from ksygen.diagnostics import (
    CODES,
    Diagnostic,
    fail,
    ordered,
    render_all,
    render_json,
    render_text,
    summary,
)


def test_severity_follows_the_code() -> None:
    assert Diagnostic.of("parse", "x").severity == "error"
    assert Diagnostic.of("pointer", "x").severity == "warning"
    assert Diagnostic.of("skipped", "x").severity == "note"
    with pytest.raises(KeyError):
        Diagnostic.of("no-such-code", "x")


def test_every_documented_code_has_a_severity() -> None:
    for code in ("internal", "limit", "map-warn", "libclang-version", "endian-bits"):
        assert code in CODES


def test_text_rendering() -> None:
    d = Diagnostic.of("pointer", "p is a pointer", file="save.h", line=3, column=9)
    assert render_text(d) == "save.h:3:9: warning[pointer]: p is a pointer"
    assert render_text(Diagnostic.of("limit", "too big")) == "error[limit]: too big"
    assert render_text(Diagnostic.of("path", "a\nb", file="x.h")) == "x.h: warning[path]: a b"


def test_json_rendering_and_summary() -> None:
    d = Diagnostic.of("pointer", "p", file="save.h", line=3, column=9, item="s.p")
    assert json.loads(render_json(d)) == {
        "severity": "warning",
        "code": "pointer",
        "message": "p",
        "file": "save.h",
        "line": 3,
        "column": 9,
        "item": "s.p",
    }
    lines = render_all([d, Diagnostic.of("libclang-version", "v")], "json")
    assert json.loads(lines[-1]) == {"summary": {"errors": 0, "warnings": 1, "notes": 1}}
    assert summary([d]) == {"errors": 0, "warnings": 1, "notes": 0}


def test_order_by_location_then_code_unlocated_last() -> None:
    a = Diagnostic.of("union", "u", file="b.h", line=1, column=1)
    b = Diagnostic.of("pointer", "p", file="a.h", line=9, column=1)
    c = Diagnostic.of("pointer", "p", file="a.h", line=2, column=5)
    d = Diagnostic.of("libclang-version", "v")
    e = Diagnostic.of("opaque", "o", file="a.h", line=2, column=5)
    f = Diagnostic.of("path", "first unlocated")
    assert ordered([d, a, f, b, c, e]) == [e, c, b, a, d, f]


def test_repeats_are_rendered_once() -> None:
    d = Diagnostic.of("pointer", "p", file="a.h", line=1)
    assert len(render_all([d, d], "text")) == 1


def test_json_round_trip() -> None:
    d = Diagnostic.of("pointer", "p", file="a.h", line=1, column=2, item="x.y")
    assert Diagnostic.from_json_obj(d.to_json_obj()) == d
    with pytest.raises(ValueError):
        Diagnostic.from_json_obj({"code": "pointer", "message": 3})


def test_fail_sets_the_exit_code() -> None:
    assert fail("libclang", "x").exit_code == 4
    assert fail("parse", "x").exit_code == 2
