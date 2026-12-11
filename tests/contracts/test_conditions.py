"""条件 AST 与静态辅助函数。"""

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from aimud.contracts.conditions import (
    CondHas,
    Condition,
    knowledge_polarity,
    referenced_ids,
    structurally_equal,
)

_ad: TypeAdapter[Any] = TypeAdapter(Condition)


def C(d: dict[str, Any]) -> Any:
    return _ad.validate_python(d)


def has(k: str) -> dict[str, Any]:
    return {"op": "has", "k": k}


def NOT(a: dict[str, Any]) -> dict[str, Any]:
    return {"op": "not", "arg": a}


def ALL(*a: dict[str, Any]) -> dict[str, Any]:
    return {"op": "all", "args": list(a)}


def ANY(*a: dict[str, Any]) -> dict[str, Any]:
    return {"op": "any", "args": list(a)}


def test_all_node_types_parse() -> None:
    nodes = [
        {"op": "true"},
        ALL({"op": "true"}),
        ANY({"op": "true"}),
        NOT({"op": "true"}),
        has("KN_a"),
        {"op": "progress_cmp", "var": "PG_a", "cmp": "ge", "value": 1},
        {"op": "item_cmp", "var": "IT_a", "cmp": "eq", "value": 0},
        {"op": "tier_cmp", "var": "CS_a", "cmp": "lt", "value": 2},
        {"op": "tier_cmp", "var": "DP_a", "cmp": "ne", "value": 2},
        {"op": "flag", "var": "FL_a", "value": False},
        {"op": "clock_cmp", "cmp": "le", "value": 3},
        {"op": "at_scene", "scene": "SC_a"},
    ]
    for n in nodes:
        assert C(n).model_dump(mode="json") == n


def test_empty_args_rejected() -> None:
    for op in ("all", "any"):
        with pytest.raises(ValidationError):
            C({"op": op, "args": []})


def test_unknown_op_and_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        C({"op": "xor"})
    with pytest.raises(ValidationError):
        C({"op": "true", "x": 1})


def test_frozen() -> None:
    c = C(has("KN_a"))
    assert isinstance(c, CondHas)
    with pytest.raises(ValidationError):
        c.k = "KN_b"


def test_referenced_ids() -> None:
    c = C(
        ALL(
            has("KN_a"),
            NOT({"op": "flag", "var": "FL_x", "value": True}),
            ANY(
                {"op": "at_scene", "scene": "SC_s"},
                {"op": "progress_cmp", "var": "PG_p", "cmp": "gt", "value": 0},
                {"op": "item_cmp", "var": "IT_i", "cmp": "ge", "value": 1},
                {"op": "tier_cmp", "var": "CS_c", "cmp": "ge", "value": 1},
                {"op": "clock_cmp", "cmp": "ge", "value": 2},
            ),
            has("KN_a"),
        )
    )
    assert referenced_ids(c) == frozenset({"KN_a", "FL_x", "SC_s", "PG_p", "IT_i", "CS_c"})
    assert referenced_ids(C({"op": "true"})) == frozenset()
    assert referenced_ids(C({"op": "clock_cmp", "cmp": "eq", "value": 1})) == frozenset()


def test_polarity_simple_and_nested_not() -> None:
    assert knowledge_polarity(C(has("KN_a"))) == [("KN_a", True)]
    assert knowledge_polarity(C(NOT(has("KN_a")))) == [("KN_a", False)]
    assert knowledge_polarity(C(NOT(NOT(has("KN_a"))))) == [("KN_a", True)]
    assert knowledge_polarity(C(NOT(NOT(NOT(has("KN_a")))))) == [("KN_a", False)]


def test_polarity_through_all_any_and_order() -> None:
    c = C(
        ALL(
            has("KN_a"),
            NOT(ANY(has("KN_b"), NOT(has("KN_c")))),
            ANY(NOT(NOT(has("KN_d"))), has("KN_e")),
            NOT(ALL(has("KN_f"))),
        )
    )
    assert knowledge_polarity(c) == [
        ("KN_a", True),
        ("KN_b", False),
        ("KN_c", True),
        ("KN_d", True),
        ("KN_e", True),
        ("KN_f", False),
    ]


def test_polarity_keeps_duplicates_and_ignores_other_nodes() -> None:
    c = C(ALL(has("KN_a"), NOT(has("KN_a")), {"op": "flag", "var": "FL_a", "value": True}))
    assert knowledge_polarity(c) == [("KN_a", True), ("KN_a", False)]
    assert knowledge_polarity(C({"op": "true"})) == []


def test_structurally_equal_ignores_dict_key_order() -> None:
    a = C({"op": "progress_cmp", "var": "PG_a", "cmp": "ge", "value": 2})
    b = C({"value": 2, "cmp": "ge", "var": "PG_a", "op": "progress_cmp"})
    assert structurally_equal(a, b)
    nested_a = C(ALL(has("KN_a"), NOT(has("KN_b"))))
    nested_b = C(
        {
            "args": [{"k": "KN_a", "op": "has"}, {"arg": {"k": "KN_b", "op": "has"}, "op": "not"}],
            "op": "all",
        }
    )
    assert structurally_equal(nested_a, nested_b)


def test_structurally_equal_detects_differences() -> None:
    assert not structurally_equal(C(has("KN_a")), C(has("KN_b")))
    assert not structurally_equal(
        C(ALL(has("KN_a"), has("KN_b"))), C(ALL(has("KN_b"), has("KN_a")))
    )
    assert not structurally_equal(C(ALL(has("KN_a"))), C(ANY(has("KN_a"))))
    assert not structurally_equal(
        C({"op": "flag", "var": "FL_a", "value": True}),
        C({"op": "flag", "var": "FL_a", "value": False}),
    )
