"""冻结的流水线契约。逐层检查 JSON 往返、上下界与跨字段约束。"""

from hashlib import sha256

import pytest
from pydantic import ValidationError

from aimud.contracts import pipeline as p
from aimud.contracts.constants import SEED_MAX, ContractModel
from aimud.contracts.freeze import canonical_bytes


def check_model[T: ContractModel](model: type[T], data: dict, *invalid: dict) -> T:
    value = model.model_validate(data)
    assert model.model_validate_json(value.model_dump_json(by_alias=True)) == value
    for overrides in invalid:
        with pytest.raises(ValidationError):
            model.model_validate(data | overrides)
    return value


def test_checkpoint_digest_and_layer_metadata() -> None:
    content = {"乙": 3, "甲": 1}
    digest = sha256('{"乙":3,"甲":1}'.encode()).hexdigest()
    assert p.content_digest({"甲": 1, "乙": 3}) == digest
    data = {
        "layer": "G5.5",
        "content": content,
        "content_hash": digest,
        "parents": ["b" * 64, "a" * 64],
        "created_at": "2026-12-13T00:00:00Z",
    }
    envelope = p.LayerEnvelope[dict[str, int]]
    checkpoint = check_model(
        envelope,
        data,
        {"content": {"甲": 3, "乙": 1}},
        {"content_hash": "0" * 64},
        {"parents": ["bad"]},
        {"created_at": "2026-12-13"},
        {"layer": "G9"},
        {"prompt_version": "G5/overlay.v1"},
        {"model_id": "local"},
        {"layer": "G1"},
    )
    assert checkpoint.parents == data["parents"]
    check_model(
        envelope,
        data | {"layer": "G1", "prompt_version": "G1/truth.v1", "model_id": "local"},
        {"model_id": None},
        {"prompt_version": ""},
    )


def test_spec_bounds_and_nested_content() -> None:
    spec = check_model(
        p.GenSpec,
        {
            "scale": "medium",
            "difficulty": "D1",
            "seed": SEED_MAX,
            "catalog_version": "v1",
            "content_prefs": {"banned_motifs": ["重生"], "banned_elements": ["沙漏"]},
            "recent_tuples": [
                {"genre_shell": "旧案", "anomaly_nature": "空白", "emotional_motif": "失落"}
            ],
        },
        {"seed": SEED_MAX + 1},
        {"seed": -1},
        {"seed": True},
        {"seed": 1.0},
        {"scale": "acts_test"},
        {"world_anchors": ["a", "b", "c"]},
        {"catalog_version": ""},
        {"banned_fingerprints": ["abc"]},
        {"content_prefs": {"unexpected": []}},
        {"recent_tuples": [{"genre_shell": "旧案"}]},
    )
    assert spec.archetype == "investigation"
    assert spec.content_prefs.banned_elements == ["沙漏"]
    assert p.content_digest(spec) == sha256(canonical_bytes(spec)).hexdigest()


@pytest.mark.parametrize("count", [2, 3])
def test_seed_card(count: int) -> None:
    check_model(
        p.SeedCard,
        {
            "genre_shell": "怪谈",
            "anomaly_nature": "空白",
            "info_gap_structure": "失忆",
            "spatial_structure": "ring",
            "emotional_motif": "失落",
            "banned_tropes": ["梦境", "幻觉", "轮回"][:count],
            "difficulty": "D2",
            "fingerprint": "d" * 64,
        },
        {"banned_tropes": ["a"]},
        {"banned_tropes": ["a", "b", "c", "d"]},
        {"fingerprint": "D" * 64},
        {"spatial_structure": "unknown"},
        {"world_anchors": ["a", "b", "c"]},
    )


def test_macro_plans(scenario_dict) -> None:
    base = scenario_dict()
    act = check_model(
        p.ActPlan,
        {
            "id": "AT_one",
            "order": 0,
            "time": {"ticks": 1, "steps_per_tick": 3},
            "ticks": [{"tick": 1, "events": ["EV_tick1"]}],
            "entry_slots": [{"slot_id": "start", "purpose": "起点"}],
            "goal_seed": "离开门房",
            "scene_budget": [1, 2],
            "action_budget": [3, 6],
        },
        {"scene_budget": [3, 2]},
        {"action_budget": [0, 1]},
        {"entry_slots": []},
        {"entry_slots": [{"slot_id": "", "purpose": "起点"}]},
        {"ticks": [{"tick": 1, "events": []}]},
        {"ticks": [{"tick": 0, "events": ["EV_tick1"]}]},
    )
    variants = [{"when": None, "seed": "时限已到"}]
    tick = check_model(
        p.GlobalEventDraft,
        {
            "id": "EV_tick1",
            "kind": "tick",
            "act": act.id,
            "effects": [],
            "narration_seed": "预兆",
            "text_variants": variants,
        },
        {"act": None},
        {"kind": "tier_cross"},
        {"text_variants": []},
        {"narration_seed": " "},
    )
    candidates = [
        {"value": value, "is_correct": i == 0, "consequence_note": "后果"}
        for i, value in enumerate(("甲", "乙", "丙"))
    ]
    choices = [
        check_model(
            p.ChoicePointPlan,
            {
                "id": f"CP_{stage}",
                "stage": stage,
                "act": act.id,
                "infer_from": ["CN_a"],
                "consume_flag": f"FL_{stage}",
                "candidates": candidates,
            },
            {"infer_from": []},
            {"candidates": candidates[:2]},
            {"candidates": [*candidates[:2], {"value": "丙", "is_correct": False}]},
        )
        for stage in ("mid", "final")
    ]
    survival = check_model(
        p.SurvivalPlan,
        {"safe_endings": ["ED_safe"], "steps": [{"act": act.id, "description": "走侧门"}]},
        {"safe_endings": []},
        {"steps": []},
        {"steps": [{"act": act.id, "description": "冒险", "uses_check": True}]},
    )
    codex = check_model(
        p.CodexPlan,
        {"id": "CX_a", "fact_refs": ["FC_a"], "unlock_on": ["ED_true"], "seed": "守夜人"},
        {"fact_refs": []},
        {"unlock_on": []},
        {"seed": " "},
    )
    endings = []
    for ending in base["endings"]:
        ending.pop("text")
        endings.append(
            check_model(
                p.EndingPlan,
                ending | {"brief": "收束", "text_variants": variants},
                {"text_variants": []},
                {"meta": {}},
            )
        )
    base["qualities"]["knowledge"][0].pop("journal")
    check_model(
        p.MacroPlan,
        {
            "title": "旧案",
            "acts": [act],
            "global_qualities": base["qualities"],
            "global_events": [tick],
            "endings": endings,
            "conclusions": base["structure"]["archetype_data"]["conclusions"],
            "choice_points": choices,
            "codex_plans": [codex],
            "survival": survival,
        },
        {"acts": []},
        {"endings": endings[:2]},
        {"choice_points": choices[:1]},
        {"conclusions": []},
    )


def test_g3_contracts() -> None:
    duty = check_model(
        p.ProvideDuty,
        {"kind": "knowledge", "target_id": "KN_a", "independent_group": 0},
        {"kind": "item"},
        {"independent_group": -1},
    )
    budgets = check_model(
        p.SceneBudgets,
        {
            "min_actions": 1,
            "max_actions": 3,
            "max_effectful_once": 1,
            "max_local_knowledge": 0,
            "max_local_flags": 0,
            "max_time_cost": 2,
            "allowed_tiered": ["CS_a"],
        },
        {"min_actions": 4},
        {"max_time_cost": 0},
        {"allowed_tiered": ["KN_a"]},
    )
    contract = check_model(
        p.SceneContract,
        {
            "scene": "SC_a",
            "act": "AT_one",
            "kind": "normal",
            "summary": "门房",
            "exits": [{"target_scene": "SC_b"}],
            "related_facts": ["FC_a"],
            "must_provide": [duty],
            "must_gate": [{"condition": {"op": "has", "k": "KN_a"}, "target_description": "出口"}],
            "budgets": budgets,
            "interactables": ["EN_a"],
            "expected_entry": "门口",
            "tone_beat": "setup",
        },
        {"tone_beat": "other"},
        {"exits": [{"target_scene": "AT_b"}]},
        {"must_gate": [{"condition": {"op": "invalid"}, "target_description": "出口"}]},
    )
    check_model(
        p.G3Artifact,
        {
            "contracts": [contract],
            "bound_macro": {"entry_slot_bindings": {"start": "SC_a"}, "bound_global_events": []},
        },
        {"bound_macro": {"entry_slot_bindings": {"start": "AT_one"}, "bound_global_events": []}},
    )


def test_expansions_and_conditional_labels() -> None:
    default = {"when": None, "seed": "进入门房"}
    check_model(
        p.SceneExpansion,
        {
            "scene": "SC_start",
            "first_visit_variants": [default],
            "revisit_variants": [default],
            "actions": [],
            "local_qualities": {
                "knowledge": [],
                "flags": [],
                "items": [],
                "progress": [],
                "tiered": [],
            },
        },
        {"first_visit_variants": []},
        {"revisit_variants": []},
    )
    patch = check_model(
        p.LabelVariantPatch,
        {
            "action": "AC_start__look",
            "variants": [{"when": {"op": "has", "k": "KN_a"}, "seed": "再看"}],
        },
        {"variants": []},
        {"variants": [default]},
    )
    check_model(p.OverlayArtifact, {"label_variants": [patch]}, {"tick_omens": []})


def test_rendered_fields() -> None:
    rendered = check_model(
        p.RenderedVariant,
        {"slot": "SC_start/first_visit", "variant_index": 0, "text": "门房。"},
        {"variant_index": -1},
        {"slot": ""},
    )
    codex = check_model(
        p.RenderedCodex,
        {"id": "CX_a", "title": "记录", "text": "灯熄了。"},
        {"id": "KN_a"},
    )
    check_model(
        p.TextRenderBundle,
        {
            "variants": [rendered],
            "journals": {"KN_a": "灯灭"},
            "codex": [codex],
            "act_goals": {"AT_one": "离开"},
        },
        {"journals": {"KN_a": " "}},
        {"journals": {"KN_a": "灯" * 61}},
        {"act_goals": {"SC_a": ""}},
    )


def test_critic_and_blind_inference() -> None:
    issue = check_model(
        p.CriticIssue,
        {
            "dimension": "npc",
            "severity": "warning",
            "refs": ["EN_a"],
            "message": "重复",
            "suggestion": "精简",
        },
        {"refs": []},
        {"dimension": "other"},
    )
    check_model(p.CriticReport, {"issues": [issue], "summary": "精简"}, {"issues": [{}]})
    check_model(
        p.BlindInferenceTrial,
        {
            "choice_point_id": "CP_a",
            "trial_index": 0,
            "permutation": [1, 2, 0],
            "with_notes_pick": 2,
            "options_only_pick": 0,
            "correct_position": 2,
        },
        {"permutation": [0, 1]},
        {"permutation": [0, 2, 2]},
        {"permutation": [0, 1, 3]},
        {"with_notes_pick": 3},
        {"options_only_pick": -1},
        {"correct_position": 3},
    )
    check_model(
        p.BlindInferenceSummary,
        {
            "choice_point_id": "CP_a",
            "n_trials": 9,
            "with_notes_hits": 7,
            "options_only_hits": 3,
            "with_notes_ci_low": 0.45,
            "options_only_ci_low": 0.12,
            "passed_inference": True,
            "flagged_option_leak": False,
        },
        {"n_trials": 0},
        {"with_notes_hits": 10},
        {"options_only_hits": 10},
        {"with_notes_ci_low": float("nan")},
        {"options_only_ci_low": float("inf")},
        {"with_notes_ci_low": -0.1},
        {"options_only_ci_low": 1.1},
    )
