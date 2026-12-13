"""G2 推理可见性在摘要处停止，G3 冗余要求则传递到摘要的每一项材料。"""

from pathlib import Path

import pytest

from aimud.archetypes.planning import (
    required_redundancy,
    validate_macro_investigation,
    verify_contract_redundancy,
)
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE
from aimud.contracts.pipeline import MacroPlan, SceneContract, strip_texts
from aimud.contracts.scenario import Scenario


@pytest.fixture
def macro():
    """借用三幕夹具的变量与接口。B 幕拿到 x、y，C 幕仅看到摘要 sum。"""
    path = Path(__file__).resolve().parents[2] / "fixtures" / "acts" / "positive_3acts.json"
    sc = strip_texts(Scenario.model_validate_json(path.read_bytes()))
    qualities = sc.qualities.model_dump()
    qualities["flags"].append(dict(id="FL_tide", act="AT_b", reversible=False, note="潮向"))
    return {
        "title": sc.meta.title,
        "acts": [
            dict(
                id=a.id,
                order=a.order,
                time=a.time,
                ticks=[t.model_dump() for t in a.clock.ticks],
                entry_slots=[dict(slot_id=a.id, purpose="入口")],
                goal_seed=a.goal_seed,
                interface_vars=list(a.interface_vars),
                scene_budget=(7, 8),
                action_budget=(70, 80),
            )
            for a in sc.structure.acts
        ],
        "global_qualities": qualities,
        "global_events": [],
        "endings": [
            dict(id=e.id, type=e.type, meta=e.meta, brief="钟声", text_variants=e.text)
            for e in sc.endings
        ],
        "conclusions": [
            dict(id="CN_mid", statement="石缆", fact_refs=["FC_a"], support_sets=[["KN_a"]]),
            dict(id="CN_tide", statement="潮向", fact_refs=["FC_x"], support_sets=[["KN_x"]]),
            dict(
                id="CN_final",
                statement="出口",
                fact_refs=["FC_c"],
                support_sets=[["CN_chart", "KN_c"]],
            ),
            dict(id="CN_chart", statement="航线", fact_refs=["FC_y"], support_sets=[["KN_sum"]]),
        ],
        "choice_points": [
            dict(
                id=f"CP_{name}",
                act=act,
                stage="final" if name == "final" else "mid",
                infer_from=[f"CN_{name}"],
                consume_flag=f"FL_{name}",
                candidates=[
                    dict(value=value, is_correct=i == 0, consequence_note="沿水路走")
                    for i, value in enumerate(("东", "南", "西"))
                ],
            )
            for name, act in (("mid", "AT_a"), ("tide", "AT_b"), ("final", "AT_c"))
        ],
        "survival": dict(safe_endings=["ED_safe"], steps=[dict(act="AT_a", description="离船")]),
    }


def _codes(raw):
    plan = MacroPlan.model_validate(raw)
    return [issue.code for issue in validate_macro_investigation(plan, MEDIUM_SCALE)]


def test_three_acts_and_multilevel_proof(macro):
    assert _codes(macro) == []
    plan = MacroPlan.model_validate(macro)
    assert required_redundancy(plan, MEDIUM_SCALE) == {
        "KN_a": 3,
        "KN_x": 3,
        "KN_y": 3,
        "KN_c": 3,
    }
    # 单独检验小档阈值。x 同时支持中段题和终局题，必须取较严的终局阈值。
    assert required_redundancy(plan, SMALL_SCALE) == {
        "KN_a": 2,
        "KN_x": 3,
        "KN_y": 3,
        "KN_c": 3,
    }
    # 先处理终局题时也不能被后一个中段题的较低要求覆盖。
    macro["choice_points"].reverse()
    assert required_redundancy(MacroPlan.model_validate(macro), SMALL_SCALE) == required_redundancy(
        plan, SMALL_SCALE
    )


def test_recursive_visibility_checks_every_alternative(macro):
    # 另一个证据组需要第一幕材料。只传给第二幕时第三幕仍不可见。
    macro["conclusions"][-1]["support_sets"].append(["CN_mid"])
    macro["acts"][0]["interface_vars"].append("KN_a")
    assert issues.E_ACT_SCOPE in _codes(macro)
    macro["acts"][1]["interface_vars"].append("KN_a")
    assert _codes(macro) == []


def test_summary_itself_must_be_visible(macro):
    macro["acts"][1]["interface_vars"].remove("KN_sum")
    assert issues.E_ACT_SCOPE in _codes(macro)


def test_conclusion_cycle(macro):
    macro["conclusions"][-1]["support_sets"] = [["CN_final"]]
    assert issues.E_CONCLUSION_CYCLE in _codes(macro)


@pytest.mark.parametrize("missing", ["infer_from", "conclusion", "knowledge"])
def test_undeclared_dependency(macro, missing):
    if missing == "infer_from":
        macro["choice_points"][0]["infer_from"] = ["CN_unknown"]
    else:
        ref = "KN_unknown" if missing == "knowledge" else "CN_unknown"
        macro["conclusions"][0]["support_sets"] = [[ref]]
    assert issues.E_REF_MISSING in _codes(macro)


@pytest.mark.parametrize("only", ["mid", "final", None])
def test_choice_point_count_and_stages(macro, only):
    if only is None:
        macro["choice_points"].pop(1)
    else:
        for point in macro["choice_points"]:
            point["stage"] = only
    assert issues.E_CP_COUNT in _codes(macro)


@pytest.mark.parametrize("correct", [0, 2])
def test_exactly_one_answer(macro, correct):
    for i, candidate in enumerate(macro["choice_points"][0]["candidates"]):
        candidate["is_correct"] = i < correct
    assert issues.E_CP_CANDIDATES in _codes(macro)


def test_candidate_minimum_also_checked_by_planner(macro):
    # 正常 JSON 输入已被 C0 的 min_length 拦下；模拟在内存中删掉一个候选。
    plan = MacroPlan.model_validate(macro)
    plan.choice_points[0].candidates.pop()
    found = validate_macro_investigation(plan, MEDIUM_SCALE)
    assert issues.E_CP_CANDIDATES in [issue.code for issue in found]


@pytest.mark.parametrize("flag", ["FL_bell", "FL_mid"])
def test_consume_flags_must_be_irreversible_and_distinct(macro, flag):
    # 先把两项都设为第二幕可见，避免越幕引用掩盖消费冲突。
    macro["acts"][0]["interface_vars"].append("FL_mid")
    macro["choice_points"][1]["consume_flag"] = flag
    assert issues.E_CP_CONSUME in _codes(macro)


def _contract(scene, *groups):
    return SceneContract.model_validate(
        dict(
            scene=scene,
            act="AT_a",
            kind="normal",
            summary="缆柱",
            exits=[],
            related_facts=["FC_a"],
            must_provide=[
                dict(kind="knowledge", target_id="KN_a", independent_group=group)
                for group in groups
            ],
            budgets=dict(
                min_actions=1,
                max_actions=8,
                max_effectful_once=2,
                max_local_knowledge=1,
                max_local_flags=1,
                max_time_cost=2,
                allowed_tiered=[],
            ),
            interactables=[],
            expected_entry="码头",
            tone_beat="setup",
        )
    )


def test_independence_by_scene_or_by_group():
    a = _contract("SC_a", 0, 1)
    b = _contract("SC_b", 0)
    assert verify_contract_redundancy([a, b], {"KN_a": 3}) == []


def test_duplicate_duty_does_not_count_and_missing_key_is_reported():
    contracts = [_contract("SC_a", 0, 0), _contract("SC_b", 0)]
    found = verify_contract_redundancy(contracts, {"KN_a": 3, "KN_missing": 2})
    assert len(found) == 2
    assert all(issue.code == issues.E_REDUNDANCY for issue in found)
    assert {ref for issue in found for ref in issue.refs} >= {"KN_a", "KN_missing"}
