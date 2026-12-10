from __future__ import annotations

import pytest

from ksygen.naming import (
    Scope,
    enumerator_ids,
    field_id,
    is_valid_id,
    snake_case,
    strip_prefix,
    type_id,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("savedAt", "saved_at"),
        ("HTTPServer", "http_server"),
        ("URLPath", "url_path"),
        ("Pos2D", "pos2_d"),
        ("hp", "hp"),
        ("HP", "hp"),
        ("already_snake", "already_snake"),
        ("Mixed_Case_Name", "mixed_case_name"),
        ("__double__under__", "double_under"),
        ("value2", "value2"),
        ("MaxHP2", "max_hp2"),
        ("a.b-c", "a_b_c"),
    ],
)
def test_snake_case(name: str, expected: str) -> None:
    assert snake_case(name) == expected


def test_strip_prefix() -> None:
    assert strip_prefix("m_hp", ["m_"]) == "hp"
    assert strip_prefix("m_", ["m_"]) == "m_"
    assert strip_prefix("hp", ["m_"]) == "hp"
    assert strip_prefix("s_count", ["m_", "s_"]) == "count"
    assert strip_prefix("m_x", []) == "m_x"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("m_requestCount", "request_count"),
        ("_hidden", "hidden"),
        ("2d", "f_2d"),
        ("_", "f_"),
        ("m_", "m"),
    ],
)
def test_field_id(name: str, expected: str) -> None:
    result = field_id(name, ["m_"])
    assert result == expected
    assert is_valid_id(result)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("SaveData", "save_data"),
        ("game::SaveData", "save_data"),
        ("TVec<double, 3>", "t_vec_double_3"),
        ("game::TVec<game::Id, 3>", "t_vec_game_id_3"),
        ("pair<int, float>", "pair_int_float"),
        ("3D", "t_3_d"),
    ],
)
def test_type_id(name: str, expected: str) -> None:
    assert type_id(name) == expected


def test_enumerators_lose_the_enum_name() -> None:
    names = ["EItemType_Weapon", "EItemType_Shield"]
    assert enumerator_ids("EItemType", names) == ["weapon", "shield"]


def test_enumerators_lose_a_common_prefix() -> None:
    assert enumerator_ids("Rarity", ["RARITY_COMMON", "RARITY_RARE"]) == ["common", "rare"]


def test_enumerators_keep_a_prefix_that_would_leave_an_invalid_name() -> None:
    assert enumerator_ids("Size", ["SIZE_1", "SIZE_2"]) == ["size_1", "size_2"]
    assert enumerator_ids("Kind", ["Kind"]) == ["kind"]


def test_enumerators_without_a_prefix() -> None:
    assert enumerator_ids("ItemKind", ["None", "Weapon"]) == ["none", "weapon"]
    assert enumerator_ids("K", ["2x"]) == ["v_2x"]


def test_scope_collisions_in_order() -> None:
    scope = Scope()
    assert scope.take("pad_end") == "pad_end"
    assert scope.take("pad_end") == "pad_end_2"
    assert scope.take("pad_end") == "pad_end_3"
    assert "pad_end_2" in scope
    reserved = Scope(["x"])
    assert reserved.take("x") == "x_2"
