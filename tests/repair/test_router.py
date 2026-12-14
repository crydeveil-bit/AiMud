import json
from pathlib import Path

import pytest

from aimud.contracts import issues as codes
from aimud.contracts.issues import Issue
from aimud.contracts.pipeline import strip_texts
from aimud.contracts.scenario import Scenario
from aimud.llm import FakeLLMClient
from aimud.repair.patcher import PatchScopeError
from aimud.repair.router import decide_repair


@pytest.fixture
def source():
    return Scenario.model_validate_json(
        (Path(__file__).parents[2] / "fixtures/acts/positive_3acts.json").read_bytes()
    )


def failure(code, *refs):
    return Issue(code=code, severity="error", message="校验未通过", refs=list(refs), layer="V4")


def decide(target, issue, client, retries=0):
    return decide_repair(
        target, [issue], llm_client=client, run_id="test", retries_in_stage=retries
    )


@pytest.mark.parametrize(
    ("code", "level", "layer", "retries"),
    [
        (codes.E_REDUNDANCY, "L2", "G3", 0),
        (codes.E_CP_CROSS_ACT, "L2", "G3", 0),
        (codes.M_BLIND_INFERENCE_FAIL, "L2", "G3", 0),
        (codes.E_NO_MENU_PLAN, "L2", "G3", 0),
        (codes.metric_code("clock_pressure", True), "L3", "G2", 0),
        (codes.metric_code("option_density", True), "L3", "G2", 0),
        (codes.E_STATE_BUDGET, "L3", "G2", 0),
        (codes.E_NO_SAFE_ENDING, "L3", "G2", 0),
        (codes.E_FACT_CONFLICT, "L4", "G1", 0),
        (codes.E_DEAD_ACTION, "L4", "G1", 3),
    ],
)
def test_rollback(source, code, level, layer, retries):
    client = FakeLLMClient([])
    result = decide(strip_texts(source), failure(code, "CP_mid", "AC_i__exit"), client, retries)
    assert result.level == level and result.action == "rollback"
    assert result.affected_scenes == ["SC_a", "SC_i"] and result.target_layer == layer
    assert not client.calls


def test_l1(source):
    patch = dict(
        scope="SC_a",
        mode="structural",
        ops=[
            dict(
                op="replace_condition",
                target="AC_a__inspect",
                field="visible_when",
                condition=dict(op="true"),
            )
        ],
    )
    client = FakeLLMClient([patch])
    result = decide(strip_texts(source), failure(codes.E_DEAD_ACTION, "AC_a__inspect"), client)
    assert result.level == "L1" and result.patch_set.scope == "SC_a"
    assert client.calls[0].tier == "mid" and client.calls[0].layer == "G5.5"
    assert json.loads(client.calls[0].user_prompt)["mode"] == "structural"


@pytest.mark.parametrize(
    "code",
    [
        codes.M_OPTION_LEAK,
        codes.E_TEXT_LENGTH,
        codes.E_STYLE_FORBIDDEN,
        codes.E_SPOILER_TERM,
        codes.metric_code("turn_chars_p95", True),
    ],
)
def test_rewrite(source, code):
    patch = dict(
        scope="SC_a",
        mode="text_only",
        ops=[dict(op="set_text_slot", slot="AC_a__inspect/label", text="核验旧印")],
    )
    result = decide(source, failure(code, "AC_a__inspect/label", "0"), FakeLLMClient([patch]))
    assert result.level == "T" and result.patch_set.mode == "text_only"


@pytest.mark.parametrize("mode,scope", [("structural", "SC_a"), ("text_only", "global")])
def test_no_widening(source, mode, scope):
    patch = dict(
        scope=scope,
        mode=mode,
        ops=[dict(op="set_text_slot", slot="AC_a__inspect/label", text="看")],
    )
    with pytest.raises(PatchScopeError):
        decide(source, failure(codes.E_STYLE_FORBIDDEN, "SC_a"), FakeLLMClient([patch]))


def test_first_choice_deterministic(source):
    draft = strip_texts(source)
    sc = draft.scenes[0]
    sc.actions.clear()
    result = decide(draft, failure(codes.E_NO_ALWAYS_ACTION, sc.id), FakeLLMClient([]))
    assert result.level == "L1" and result.action == "deterministic_patch"


def test_real_validator_recheck(source):
    from aimud.archetypes import InvestigationPlugin
    from aimud.contracts.config import ACTS_TEST_SCALE
    from aimud.contracts.pipeline import materialize_structural_preview
    from aimud.repair import apply_patch_set

    draft = strip_texts(source)
    cp = draft.structure.archetype_data.choice_points[0]
    action = next(a for s in draft.scenes for a in s.actions if a.id == cp.candidates[0].action)
    visible = action.visible_when
    from aimud.contracts.conditions import CondAll, CondFlag, CondTrue

    without = [c for c in visible.args if not isinstance(c, CondFlag) or c.var != cp.consume_flag]
    changed = action.model_copy(
        update={"visible_when": CondAll(op="all", args=without) if without else CondTrue(op="true")}
    )
    actions = next(s.actions for s in draft.scenes if s.id == cp.scene)
    actions[actions.index(action)] = changed
    plugin = InvestigationPlugin(ACTS_TEST_SCALE)

    def errors(d):
        return [
            i
            for i in plugin.static_checks(materialize_structural_preview(d))
            if i.code == codes.E_CP_UNIFORM
        ]

    problems = errors(draft)
    assert problems
    direct = decide_repair(
        draft, problems, llm_client=FakeLLMClient([]), run_id="test", retries_in_stage=0
    )
    assert direct.action == "deterministic_patch"
    updated, changes = apply_patch_set(draft, direct.patch_set)
    assert changes and not errors(updated)
    assert errors(draft) == problems


def test_structural_feedback_excludes_text_preferences(source):
    patch = dict(
        scope="SC_a",
        mode="structural",
        ops=[dict(op="set_field", target="AC_a__inspect", field="time_cost", value=1)],
    )
    client = FakeLLMClient([patch])
    decide_repair(
        strip_texts(source),
        [failure(codes.E_DEAD_ACTION, "AC_a__inspect")],
        llm_client=client,
        run_id="test",
        retries_in_stage=1,
        feedback="检查字段路径",
        content_prefs=("旧梦",),
    )
    payload = json.loads(client.calls[0].user_prompt)
    assert payload["feedback"] == "检查字段路径"
    assert "content_prefs" not in payload


@pytest.mark.parametrize("refs,level", [(["SC_a"], "L2"), ([], "L3")])
def test_rendered_non_text_never_requests_structural_patch(source, refs, level):
    client = FakeLLMClient([])
    directive = decide(source, failure(codes.E_DEAD_ACTION, *refs), client)
    assert directive.level == level and directive.action == "rollback"
    assert not client.calls


def test_single_mid_failure_returns_to_scene_without_m8(source):
    client = FakeLLMClient([])
    cp = next(c for c in source.structure.archetype_data.choice_points if c.stage == "mid")
    result = decide(strip_texts(source), failure(codes.E_CP_MID_NO_EFFECT, cp.id), client)
    assert (result.level, result.target_layer, result.affected_scenes) == ("L2", "G4", [cp.scene])
    assert not client.calls


def test_journal_repair_supplies_exact_op_and_facts(source):
    k = source.qualities.knowledge[0]
    patch = dict(
        scope="global",
        mode="text_only",
        ops=[dict(op="set_journal", knowledge=k.id, journal="一页旧记录。")],
    )
    client = FakeLLMClient([patch])
    result = decide(source, failure(codes.E_SPOILER_TERM, k.id + "/journal", "0"), client)
    assert result.level == "T"
    payload = json.loads(client.calls[0].user_prompt)
    row = next(item for item in payload["target"]["slots"] if item.get("knowledge") == k.id)
    assert row["op"] == "set_journal" and "slot" not in row
    assert row["limit"] == 60 and row["allowed_facts"] == sorted(k.fact_refs)


def test_repair_feedback_removes_free_text_but_keeps_full_outcome_paths(source):
    slot = "AC_a__inspect/outcome/success/text"
    patch = dict(
        scope="SC_a",
        mode="text_only",
        ops=[dict(op="set_text_slot", slot=slot, text="旧柜发出轻响。")],
    )
    client = FakeLLMClient([patch])
    error = failure(codes.E_STYLE_FORBIDDEN, slot, "0", "Authorization: Bearer secret")
    decide(source, error.model_copy(update={"message": "private-body"}), client)
    payload = client.calls[0].user_prompt
    assert json.loads(payload)["issues"][0]["refs"] == [slot, "0"]
    assert "secret" not in payload and "private-body" not in payload
