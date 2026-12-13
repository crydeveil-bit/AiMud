"""调查原型：derivable 与 key_knowledge。"""

from typing import Any

import pytest
from pydantic import ValidationError

from aimud.contracts.archetypes.investigation import (
    Conclusion,
    InvestigationData,
    derivable,
    key_knowledge,
)
from aimud.contracts.scenario import Scenario


def concl(cid: str, *support_sets: list[str]) -> dict[str, Any]:
    return {
        "id": cid,
        "statement": "s",
        "fact_refs": ["FC_a"],
        "support_sets": [list(s) for s in support_sets],
    }


def data(*concls: dict[str, Any]) -> InvestigationData:
    return InvestigationData.model_validate(
        {"archetype": "investigation", "conclusions": list(concls), "choice_points": []}
    )


def ks(*k: str) -> frozenset[str]:
    return frozenset(k)


# ---------------------------------------------------------------- derivable


def test_derivable_empty_knowledge_and_empty_data() -> None:
    assert derivable(data(), ks()) == ks()
    assert derivable(data(concl("CN_a", ["KN_a"])), ks()) == ks()


def test_derivable_single_support_set() -> None:
    d = data(concl("CN_a", ["KN_a", "KN_b"]))
    assert derivable(d, ks("KN_a", "KN_b")) == ks("CN_a")
    assert derivable(d, ks("KN_a", "KN_b", "KN_c")) == ks("CN_a")


def test_derivable_not_satisfied_not_added() -> None:
    d = data(concl("CN_a", ["KN_a", "KN_b"]))
    assert derivable(d, ks("KN_a")) == ks()
    assert derivable(d, ks("KN_b", "KN_c")) == ks()


def test_derivable_multiple_support_sets_any_one_suffices() -> None:
    d = data(concl("CN_a", ["KN_a", "KN_b"], ["KN_c"], ["KN_d", "KN_e"]))
    assert derivable(d, ks("KN_c")) == ks("CN_a")
    assert derivable(d, ks("KN_d", "KN_e")) == ks("CN_a")
    assert derivable(d, ks("KN_a", "KN_e")) == ks()


def test_derivable_multi_level() -> None:
    d = data(
        concl("CN_a", ["KN_a"]),
        concl("CN_b", ["CN_a", "KN_b"]),
        concl("CN_c", ["CN_b"]),
    )
    assert derivable(d, ks("KN_a")) == ks("CN_a")
    assert derivable(d, ks("KN_a", "KN_b")) == ks("CN_a", "CN_b", "CN_c")
    assert derivable(d, ks("KN_b")) == ks()


def test_derivable_fixpoint_needs_multiple_rounds_with_reverse_declaration() -> None:
    # 被依赖的结论声明在后面：单遍扫描不够，必须迭代至不动点
    d = data(
        concl("CN_d", ["CN_c"]),
        concl("CN_c", ["CN_b"]),
        concl("CN_b", ["CN_a"]),
        concl("CN_a", ["KN_a"]),
    )
    assert derivable(d, ks("KN_a")) == ks("CN_a", "CN_b", "CN_c", "CN_d")
    assert derivable(d, ks()) == ks()


def test_derivable_conclusion_item_must_be_derived_not_just_named() -> None:
    d = data(concl("CN_a", ["CN_b"]), concl("CN_b", ["KN_x"]))
    assert derivable(d, ks("CN_b")) == ks()  # 结论 ID 不能当作知识传入
    assert derivable(d, ks("KN_x")) == ks("CN_a", "CN_b")


def test_derivable_mixed_support_set() -> None:
    d = data(concl("CN_a", ["KN_a"]), concl("CN_b", ["CN_a", "KN_b"], ["KN_z"]))
    assert derivable(d, ks("KN_a")) == ks("CN_a")
    assert derivable(d, ks("KN_a", "KN_b")) == ks("CN_a", "CN_b")
    assert derivable(d, ks("KN_z")) == ks("CN_b")


def test_derivable_local_knowledge_ids() -> None:
    d = data(concl("CN_a", ["KN_ward3__stain"]))
    assert derivable(d, ks("KN_ward3__stain")) == ks("CN_a")


# ---------------------------------------------------------------- key_knowledge


def _action(
    builders: Any,
    aid: str,
    *,
    visible: dict[str, Any] | None = None,
    enabled: dict[str, Any] | None = None,
    effects: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    a = builders["check_action"]()
    a["id"] = aid
    a["check"] = None
    block = builders["block"]()
    block["effects"] = effects or []
    a["outcomes"] = [["success", block]]
    if visible is not None:
        a["visible_when"] = visible
    a["enabled_when"] = enabled
    return a


def _scenario(
    builders: Any,
    actions: list[dict[str, Any]],
    cps: list[dict[str, Any]] | None = None,
    concls: list[dict[str, Any]] | None = None,
) -> Scenario:
    d = builders["scenario"]()
    d["scenes"][0]["actions"].extend(actions)
    d["structure"]["archetype_data"]["choice_points"] = cps or []
    if concls is not None:
        d["structure"]["archetype_data"]["conclusions"] = concls
    return Scenario.model_validate(d)


def _has(k: str) -> dict[str, Any]:
    return {"op": "has", "k": k}


def _cp(infer_from: list[str], cid: str = "CP_a") -> dict[str, Any]:
    return {
        "id": cid,
        "scene": "SC_start",
        "stage": "final",
        "infer_from": infer_from,
        "candidates": [],
        "consume_flag": "FL_seen",
    }


def test_key_knowledge_empty(builders: Any) -> None:
    assert key_knowledge(_scenario(builders, [])) == ks()


def test_key_knowledge_part1_choice_point_inference(builders: Any) -> None:
    concls = [
        concl("CN_a", ["KN_a"], ["KN_y"]),
        concl("CN_b", ["CN_a", "KN_x"]),
        concl("CN_unused", ["KN_unused"]),
    ]
    sc = _scenario(builders, [], [_cp(["CN_b"])], concls)
    assert key_knowledge(sc) == ks("KN_a", "KN_y", "KN_x")


def test_key_knowledge_part1_multiple_cps_and_infer_from(builders: Any) -> None:
    concls = [concl("CN_a", ["KN_a"]), concl("CN_b", ["KN_b"]), concl("CN_c", ["KN_c"])]
    sc = _scenario(builders, [], [_cp(["CN_a", "CN_b"], "CP_a"), _cp(["CN_c"], "CP_b")], concls)
    assert key_knowledge(sc) == ks("KN_a", "KN_b", "KN_c")


def test_key_knowledge_part1_shared_subconclusion_and_missing_ref(builders: Any) -> None:
    concls = [concl("CN_a", ["KN_a"]), concl("CN_b", ["CN_a"], ["CN_ghost", "CN_a"])]
    sc = _scenario(builders, [], [_cp(["CN_b", "CN_a"])], concls)
    assert key_knowledge(sc) == ks("KN_a")


def test_key_knowledge_part2_progress_spine_action(builders: Any) -> None:
    a = _action(
        builders,
        "AC_start__advance",
        visible={"op": "all", "args": [_has("KN_p"), {"op": "true"}]},
        enabled=_has("KN_q"),
        effects=[{"type": "add_progress", "var": "PG_main", "delta": 1}],
    )
    assert key_knowledge(_scenario(builders, [a])) == ks("KN_p", "KN_q")
    b = _action(
        builders,
        "AC_start__set",
        visible=_has("KN_r"),
        effects=[{"type": "set_progress", "var": "PG_main", "value": 2}],
    )
    assert key_knowledge(_scenario(builders, [b])) == ks("KN_r")


def test_key_knowledge_part2_move_to_counts(builders: Any) -> None:
    a = _action(
        builders,
        "AC_start__go",
        visible=_has("KN_door"),
        effects=[{"type": "move_to", "scene": "SC_start"}],
    )
    assert key_knowledge(_scenario(builders, [a])) == ks("KN_door")


def test_key_knowledge_part2_non_spine_progress_not_counted(builders: Any) -> None:
    d = builders["scenario"]()
    d["qualities"]["progress"].append(
        {"id": "PG_other", "act": "AT_one", "min": 0, "max": 3, "initial": 0, "note": "n"}
    )
    a = _action(
        builders,
        "AC_start__other",
        visible=_has("KN_nope"),
        effects=[
            {"type": "add_progress", "var": "PG_other", "delta": 1},
            {"type": "grant_knowledge", "k": "KN_a"},
            {"type": "set_flag", "var": "FL_seen", "value": True},
        ],
    )
    d["scenes"][0]["actions"].append(a)
    assert key_knowledge(Scenario.model_validate(d)) == ks()


def test_key_knowledge_part2_negative_polarity_not_counted(builders: Any) -> None:
    a = _action(
        builders,
        "AC_start__neg",
        visible={"op": "not", "arg": _has("KN_neg")},
        enabled={"op": "all", "args": [_has("KN_pos"), {"op": "not", "arg": _has("KN_neg2")}]},
        effects=[{"type": "add_progress", "var": "PG_main", "delta": 1}],
    )
    assert key_knowledge(_scenario(builders, [a])) == ks("KN_pos")


def test_key_knowledge_part2_double_negation_is_positive(builders: Any) -> None:
    a = _action(
        builders,
        "AC_start__nn",
        visible={"op": "not", "arg": {"op": "not", "arg": _has("KN_nn")}},
        effects=[{"type": "add_progress", "var": "PG_main", "delta": 1}],
    )
    assert key_knowledge(_scenario(builders, [a])) == ks("KN_nn")


def test_key_knowledge_part2_any_outcome_suffices(builders: Any) -> None:
    a = builders["check_action"]()
    a["id"] = "AC_start__risky"
    a["visible_when"] = _has("KN_risk")
    a["outcomes"][1][1]["effects"] = [{"type": "add_progress", "var": "PG_main", "delta": 1}]
    assert key_knowledge(_scenario(builders, [a])) == ks("KN_risk")


def test_key_knowledge_part2_event_conditions_ignored(builders: Any) -> None:
    d = builders["scenario"]()
    ev = builders["conditional_event"]()
    ev["when"] = _has("KN_event")
    ev["effects"] = [{"type": "add_progress", "var": "PG_main", "delta": 1}]
    d["events"].append(ev)
    assert key_knowledge(Scenario.model_validate(d)) == ks()


def test_key_knowledge_union_of_both_parts(builders: Any) -> None:
    a = _action(
        builders,
        "AC_start__advance",
        visible=_has("KN_p"),
        effects=[{"type": "add_progress", "var": "PG_main", "delta": 1}],
    )
    sc = _scenario(builders, [a], [_cp(["CN_a"])], [concl("CN_a", ["KN_a"])])
    assert key_knowledge(sc) == ks("KN_a", "KN_p")


@pytest.mark.parametrize("groups", [[], [[]], [[], ["KN_x"]]])
def test_empty_support_rejected(groups: list[list[str]]) -> None:
    with pytest.raises(ValidationError) as exc:
        data(concl("CN_a", *groups))
    assert exc.value.errors()[0]["type"] == "E_SUPPORT_EMPTY"


def test_support_schema_requires_nonempty_groups() -> None:
    schema = Conclusion.model_json_schema()["properties"]["support_sets"]
    assert schema["minItems"] == schema["items"]["minItems"] == 1
