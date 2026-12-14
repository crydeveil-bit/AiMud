"""G1/G2 使用真实结构化调用和离线输出，单独拒绝每类语义错误。"""

import json
from copy import deepcopy

import pytest

from aimud.compiler.common import GateError
from aimud.compiler.g1_truth import generate_truth
from aimud.compiler.g2_macro import generate_macro
from aimud.contracts import issues
from aimud.contracts.config import SMALL_SCALE
from aimud.contracts.pipeline import content_digest
from aimud.llm import FakeLLMClient, StructuredOutputError
from aimud.seeder import sample_seed_card

from .sample import CATALOG, SPEC, TRUTH, macro, variants


def _generate(plan, *, catalog=CATALOG, spec=SPEC, scale=SMALL_SCALE):
    client = FakeLLMClient([TRUTH, plan])
    card = sample_seed_card(spec)
    truth = generate_truth(spec, card, llm_client=client, run_id="mail", feedback="保留铜柄")
    result = generate_macro(
        spec, card, truth, catalog, scale, llm_client=client, run_id="mail", feedback="先查回执"
    )
    assert truth.parents == [card.content_hash]
    assert result.parents == [card.content_hash, truth.content_hash]
    assert [(c.layer, c.tier, c.prompt_version) for c in client.calls] == [
        ("G1", "strong", "G1/truth.v1"),
        ("G2", "strong", "G2/macro.v1"),
    ]
    one, two = [json.loads(c.user_prompt) for c in client.calls]
    assert one["feedback"] == "保留铜柄" and two["feedback"] == "先查回执"
    assert two["truth"] == truth.content.model_dump(mode="json")
    assert two["catalog"] == catalog.model_dump(mode="json")
    assert result.model_id == "fake-strong" and result.content_hash == content_digest(
        result.content
    )
    return result.content


def test_strong_layers_and_anchor():
    spec = SPEC.model_copy(update={"world_anchors": ["铜柄"]})
    assert _generate(macro(), spec=spec).title == "退信局"


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("cycle", issues.E_TIMELINE_CYCLE),
        ("unknown_time", issues.E_REF_MISSING),
        ("missing_entity", issues.E_REF_MISSING),
        ("missing_anchor", issues.E_REF_MISSING),
        ("missing_fact", issues.E_REF_MISSING),
        ("duplicate_entity", issues.E_ID_DUP),
        ("conflict", issues.E_FACT_CONFLICT),
        ("short", issues.E_SPOILER_TERM),
        ("empty", issues.E_SPOILER_TERM),
    ],
)
def test_truth_rejected(case, code):
    raw = deepcopy(TRUTH)
    spec = SPEC
    fact = raw["facts"][0]
    if case == "cycle":
        raw["timeline"] = dict(
            points=[dict(id="TM_a", label="早"), dict(id="TM_b", label="晚")],
            before=[["TM_a", "TM_b"], ["TM_b", "TM_a"]],
        )
    elif case == "unknown_time":
        fact["time"] = "TM_unknown"
    elif case == "missing_entity":
        fact["entity"] = "EN_absent"
    elif case == "missing_anchor":
        spec = SPEC.model_copy(update={"world_anchors": ["十字裂纹"]})
    elif case == "missing_fact":
        raw["twists"].append(dict(id="TW_turn", statement="正印", reinterprets=["FC_absent"]))
    elif case == "duplicate_entity":
        raw["entities"].append(raw["entities"][0])
    elif case == "conflict":
        raw["facts"].append(dict(fact, id="FC_other", value="西"))
    else:
        fact["spoiler_terms"] = ["  印　" if case == "short" else ""]
    with pytest.raises(GateError) as error:
        generate_truth(spec, sample_seed_card(spec), llm_client=FakeLLMClient([raw]), run_id="r")
    assert error.value.code == code


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("steps", issues.E_DIM_LIMIT),
        ("ticks", issues.E_DIM_LIMIT),
        ("tiered", issues.E_DIM_LIMIT),
        ("flags", issues.E_DIM_LIMIT),
        ("interface", issues.E_DIM_LIMIT),
        ("unknown_fact", issues.E_REF_MISSING),
        ("cycle", issues.E_CONCLUSION_CYCLE),
        ("ending", issues.E_ENDING_META),
        ("goal", issues.E_NO_SAFE_ENDING),
        ("codex", issues.E_CODEX_DEF),
        ("missing_tick", issues.E_CLOCK_KEYS),
        ("timeout", issues.E_TIMEOUT_OMEN_MISSING),
        ("missing_exit", issues.E_CLOCK_END_UNBOUND),
        ("scope", issues.E_ACT_SCOPE),
    ],
)
def test_macro_rejected(case, code):
    plan = deepcopy(macro())
    act = plan["acts"][0]
    q = plan["global_qualities"]
    if case == "steps":
        act["time"]["steps_per_tick"] = 5
    elif case == "ticks":
        act["time"]["ticks"] = 3
    elif case == "tiered":
        q["tiered"] = [
            dict(
                id=f"CS_t{i}",
                kind="cost",
                cost_class="CC_mind",
                note="遗忘",
                initial=0,
                tiers=[dict(index=0, name="清醒"), dict(index=1, name="混沌")],
            )
            for i in range(3)
        ]
    elif case == "flags":
        q["flags"].extend(
            dict(id=f"FL_r{i}", act=act["id"], reversible=True, note="灯") for i in range(5)
        )
    elif case == "interface":
        act["interface_vars"] = ["FL_mid"]
    elif case == "unknown_fact":
        plan["conclusions"][0]["fact_refs"] = ["FC_absent"]
    elif case == "cycle":
        plan["conclusions"][0]["support_sets"] = [["CN_stamp"]]
    elif case == "ending":
        plan["endings"][0]["meta"]["outcome"] = "dead"
    elif case == "goal":
        plan["survival"]["safe_endings"] = ["ED_fail"]
    elif case == "codex":
        plan["codex_plans"][0]["unlock_on"] = ["ED_safe"]
    elif case == "missing_tick":
        act["ticks"].pop()
    elif case == "timeout":
        plan["global_events"][-2]["is_doom_omen"] = False
    elif case == "missing_exit":
        plan["global_events"][-1]["effects"] = []
    elif case == "scope":
        plan["survival"]["steps"][0]["required_knowledge"] = ["KN_absent"]
    with pytest.raises(GateError) as error:
        _generate(plan)
    assert error.value.code == code


def test_check_on_survival_path_rejected_by_l0():
    plan = macro()
    plan["survival"]["steps"][0]["uses_check"] = True
    client = FakeLLMClient([TRUTH, *([plan] * 4)])
    card = sample_seed_card(SPEC)
    truth = generate_truth(SPEC, card, llm_client=client, run_id="r")
    with pytest.raises(StructuredOutputError):
        generate_macro(SPEC, card, truth, CATALOG, SMALL_SCALE, llm_client=client, run_id="r")
    assert "uses_check" in client.calls[-1].user_prompt


def test_catalog_lock_and_witness():
    plan = deepcopy(macro())
    plan["entry_hooks"] = [
        dict(id="HK_key", requires_tag="TG_key", grants_item="IT_key", consume_on_use=True)
    ]
    plan["global_qualities"]["items"].append(
        dict(id="IT_key", name="铜匙", act="AT_hall", max=1, initial=0, note="开启退信柜")
    )
    assert _generate(plan).entry_hooks[0].id == "HK_key"
    with pytest.raises(GateError, match=issues.E_CATALOG_DEF):
        _generate(plan, catalog=CATALOG.model_copy(update={"version": "different"}))
    retired = CATALOG.model_copy(update={"items": CATALOG.items[:1]})
    with pytest.raises(GateError, match=issues.E_HOOK_NO_WITNESS):
        _generate(plan, catalog=retired)
    plan["global_qualities"]["items"][0]["exportable"] = "CI_key"
    with pytest.raises(GateError, match=issues.E_HOOK_DEF):
        _generate(plan)


def test_summary_requires_exact_material_order_and_single_source():
    plan = macro()
    knowledge = plan["global_qualities"]["knowledge"]
    keys = ["KN_mark", "KN_seal"]
    knowledge.extend(
        [dict(knowledge[0], id="KN_seal"), dict(knowledge[0], id="KN_sum", summary_of=keys)]
    )
    event = dict(
        id="EV_sum",
        kind="conditional",
        act="AT_hall",
        trigger_mode="once",
        when=dict(op="all", args=[dict(op="has", k=k) for k in keys]),
        effects=[dict(type="grant_knowledge", k="KN_sum")],
        narration_seed="合记",
        text_variants=variants("两枚戳印对齐。"),
    )
    plan["global_events"].append(event)
    assert _generate(plan).global_events[-1].id == "EV_sum"
    event["when"]["args"].reverse()
    with pytest.raises(GateError, match=issues.E_SUMMARY_DEF):
        _generate(plan)
    plan["global_events"].pop()
    with pytest.raises(GateError, match=issues.E_SUMMARY_DEF):
        _generate(plan)


@pytest.mark.parametrize("many", [False, True])
def test_budget_hints_do_not_block_generation(many):
    plan = macro()
    knowledge = plan["global_qualities"]["knowledge"]
    for i in range(10 if many else 2):
        knowledge.append(dict(knowledge[0], id=f"KN_more{i}"))
    if not many:
        plan["conclusions"][0]["support_sets"] = [[k["id"] for k in knowledge]]
    with pytest.warns(RuntimeWarning, match="知识 11 位" if many else "once 9 条"):
        assert _generate(plan).title


@pytest.mark.parametrize("group", ["endings", "global_events"])
@pytest.mark.parametrize("case", ["missing", "duplicate", "first"])
def test_g2_requires_exactly_one_last_default(group, case):
    plan = macro()
    row = plan[group][0]
    default = {"seed": "默认"}
    conditional = {"when": {"op": "true"}, "seed": "条件"}
    row["text_variants"] = {
        "missing": [conditional],
        "duplicate": [default, default],
        "first": [default, conditional],
    }[case]
    with pytest.raises(GateError, match=issues.E_VARIANT_DEFAULT) as caught:
        _generate(plan)
    assert caught.value.issues[0].refs == [row["id"]]


@pytest.mark.parametrize("case", ["tick_when", "tick_trigger", "scenes", "actions", "floors"])
def test_g2_preflights_seeded_skeleton(case):
    plan = macro()
    scale = SMALL_SCALE
    if case == "tick_when":
        plan["global_events"][0]["when"] = {"op": "true"}
    elif case == "tick_trigger":
        plan["global_events"][0]["trigger_mode"] = "once"
    elif case == "scenes":
        plan["acts"][0]["scene_budget"] = [1, 2]
    elif case == "actions":
        plan["acts"][0]["action_budget"] = [1, 4]
    else:
        # 总预算符合测试规模，但不足以兑现各场景的出口和候选。
        scale = SMALL_SCALE.model_copy(update={"actions": (11, 11)})
        plan["acts"][0]["action_budget"] = [11, 11]
    code = issues.E_EVENT_DEF if case.startswith("tick") else issues.E_DIM_LIMIT
    with pytest.raises(GateError, match=code):
        _generate(plan, scale=scale)


@pytest.mark.parametrize("field", ["progress_spines", "fact_refs"])
def test_g2_duplicate_collections(field):
    plan = macro()
    if field == "progress_spines":
        plan[field] = ["PG_lamp"] * 2
    else:
        plan["codex_plans"][0][field] = ["FC_mark"] * 2
    with pytest.raises(GateError, match=field) as exc:
        _generate(plan)
    assert exc.value.code == issues.E_ID_DUP


def test_g2_unknown_ending_scene():
    plan = macro()
    plan["endings"][0]["text_variants"].insert(
        0, dict(when=dict(op="at_scene", scene="SC_missing"), seed="门口")
    )
    with pytest.raises(GateError) as exc:
        _generate(plan)
    assert exc.value.code == issues.E_REF_MISSING


@pytest.mark.parametrize("separate", [True, False])
def test_summary_material_cannot_first_arrive_on_ending_tick(separate):
    plan = macro()
    knowledge = plan["global_qualities"]["knowledge"]
    keys = ["KN_mark", "KN_seal"]
    knowledge.extend(
        [dict(knowledge[0], id="KN_seal"), dict(knowledge[0], id="KN_sum", summary_of=keys)]
    )
    events = plan["global_events"]
    last = events[-1]
    events.append(
        dict(
            id="EV_sum",
            kind="conditional",
            act="AT_hall",
            trigger_mode="once",
            when={"op": "all", "args": [{"op": "has", "k": k} for k in keys]},
            effects=[dict(type="grant_knowledge", k="KN_sum")],
            narration_seed="摘要",
            text_variants=variants("摘要"),
        )
    )
    grant = dict(type="grant_knowledge", k="KN_seal")
    if separate:
        events.append(dict(last, id="EV_material", effects=[grant]))
        plan["acts"][0]["ticks"][-1]["events"].insert(0, "EV_material")
    else:
        last["effects"].insert(0, grant)
    with pytest.raises(GateError, match=issues.E_SUMMARY_UNDELIVERED) as exc:
        _generate(plan)
    assert "KN_seal" in exc.value.issues[0].refs
    events[1]["effects"].append(grant)
    assert _generate(plan).title


@pytest.mark.parametrize(
    "case, code",
    [
        ("effect", issues.E_REF_MISSING),
        ("ending", issues.E_REF_MISSING),
        ("condition", issues.E_REF_MISSING),
        ("cross", issues.E_TIER_EVENT_REF),
    ],
)
def test_global_refs_fail_before_scene_generation(case, code):
    plan = macro()
    events = plan["global_events"]
    if case == "effect":
        events[0]["effects"].append(dict(type="grant_knowledge", k="KN_unknown"))
    elif case == "ending":
        events[0]["effects"].append(dict(type="end_scenario", ending="ED_unknown"))
    elif case == "condition":
        plan["endings"][0]["text_variants"].insert(
            0, dict(when=dict(op="flag", var="FL_unknown", value=True), seed="回执")
        )
    else:
        events.append(dict(events[0], id="EV_extra", kind="tier_cross", act=None))
    with pytest.raises(GateError, match=code):
        _generate(plan)


def test_dense_action_budget_is_advisory():
    plan = macro()
    plan["acts"][0].update(scene_budget=[8, 8], action_budget=[60, 78])
    with pytest.warns(RuntimeWarning, match="option_density"):
        assert _generate(plan).title
