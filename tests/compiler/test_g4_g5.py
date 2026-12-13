"""G4/G5 使用同一份 G3 骨架，逐层验证越权、合同缺失与预算。"""

import json
from copy import deepcopy

import pytest

from aimud.compiler.common import GateError
from aimud.compiler.g1_truth import generate_truth
from aimud.compiler.g2_macro import generate_macro
from aimud.compiler.g3_skeleton import generate_g3
from aimud.compiler.g4_scene import generate_scene, validate_expansion
from aimud.compiler.g5_overlay import generate_overlay
from aimud.contracts import issues
from aimud.contracts.config import SMALL_SCALE
from aimud.contracts.pipeline import SceneExpansion
from aimud.llm import FakeLLMClient
from aimud.seeder import sample_seed_card

from .sample import CATALOG, SPEC, respond, scene, variants


@pytest.fixture(scope="module")
def inputs():
    client = FakeLLMClient(respond)
    seed = sample_seed_card(SPEC)
    truth = generate_truth(SPEC, seed, llm_client=client, run_id="r")
    plan = generate_macro(SPEC, seed, truth, CATALOG, SMALL_SCALE, llm_client=client, run_id="r")
    g3 = generate_g3(SPEC, seed, truth, plan, SMALL_SCALE, llm_client=client, run_id="r")
    return truth, plan, g3


@pytest.fixture(scope="module")
def expansions(inputs):
    client = FakeLLMClient(respond)
    return [
        generate_scene(c.scene, *inputs, llm_client=client, run_id="r")
        for c in inputs[2].content.contracts
    ]


def test_envelopes_and_payloads(inputs, expansions):
    truth, plan, g3 = inputs
    client = FakeLLMClient(respond)
    first = generate_scene("SC_a0_n0", *inputs, llm_client=client, run_id="r", feedback="修正")
    assert first.parents == [truth.content_hash, plan.content_hash, g3.content_hash]
    assert first.prompt_version == "G4/scene.v1"
    payload = json.loads(client.calls[0].user_prompt)
    assert payload["contract"] == g3.content.contracts[0].model_dump(mode="json")
    assert payload["entities"][0]["anchors"] == ["铜柄"]
    assert payload["facts"][0]["id"] == "FC_mark"
    assert payload["feedback"] == "修正"
    saved = [e.model_dump_json() for e in expansions]
    overlay = generate_overlay(plan, g3, expansions[::-1], llm_client=client, run_id="r")
    assert overlay.parents == [
        plan.content_hash,
        g3.content_hash,
        *(e.content_hash for e in expansions),
    ]
    assert overlay.prompt_version == "G5/overlay.v1"
    assert [e.model_dump_json() for e in expansions] == saved
    assert [c.tier for c in client.calls] == ["mid", "mid"]
    assert overlay.content.label_variants[0].action == "AC_a0_n0__stamp"
    assert overlay.content.scene_overlays[0].id == "OV_glow"


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("scope", issues.E_LOCAL_SCOPE),
        ("foreign", issues.E_LOCAL_SCOPE),
        ("missing", issues.E_REF_MISSING),
        ("extra", issues.E_DIM_LIMIT),
        ("once", issues.E_DIM_LIMIT),
        ("time", issues.E_TIME_COST),
        ("flags", issues.E_DIM_LIMIT),
        ("progress", issues.E_DIM_LIMIT),
        ("always", issues.E_NO_ALWAYS_ACTION),
        ("event", issues.E_LOCAL_EVENT_SCOPE),
        ("missing_exit", issues.E_STRUCTURE),
        ("new_exit", issues.E_STRUCTURE),
        ("provision", issues.E_REDUNDANCY),
        ("polarity", issues.E_POLARITY),
        ("variants", issues.E_VARIANT_DEFAULT),
    ],
)
def test_scene_rejects_invalid_contract(inputs, case, code):
    raw = deepcopy(scene(inputs[2].content.contracts[0].model_dump(mode="json")))
    actions = raw["actions"]
    first = actions[0]
    if case == "scope":
        first["id"] = "AC_other__stamp"
    elif case == "foreign":
        first["enabled_when"] = dict(op="has", k="KN_other__stamp")
    elif case == "missing":
        first["outcomes"][0][1]["effects"][0]["k"] = "KN_missing"
    elif case == "extra":
        actions.append(dict(first, id="AC_a0_n0__extra"))
    elif case == "once":
        for a in actions[:3]:
            a["repeat"] = "once"
    elif case == "time":
        first["time_cost"] = 3
    elif case == "flags":
        raw["local_qualities"]["flags"] = [
            dict(id=f"FL_a0_n0__f{i}", reversible=False, note="旧戳") for i in range(2)
        ]
    elif case == "progress":
        raw["local_qualities"]["progress"] = [
            dict(id=f"PG_a0_n0__counter{i}", act=None, max=2, initial=0, note="计数")
            for i in range(2)
        ]
    elif case == "always":
        for a in actions:
            a["enabled_when"] = {"op": "true"}
    elif case == "event":
        raw["local_events"] = [
            dict(
                id="EV_a0_n0__ring",
                kind="conditional",
                when={"op": "true"},
                trigger_mode="once",
                effects=[],
                text=variants("门铃"),
                narration_seed="门铃",
            )
        ]
    elif case == "missing_exit":
        actions[2]["outcomes"][0][1]["effects"].pop()
    elif case == "new_exit":
        actions[2]["outcomes"][0][1]["effects"][-1]["scene"] = "SC_a0_n4"
    elif case == "provision":
        first["outcomes"][0][1]["effects"] = []
    elif case == "polarity":
        first["visible_when"] = dict(op="not", arg=dict(op="has", k="KN_mark"))
    elif case == "variants":
        raw["revisit_variants"] *= 2
    with pytest.raises(GateError) as exc:
        generate_scene(raw["scene"], *inputs, llm_client=FakeLLMClient([raw]), run_id="r")
    assert exc.value.code == code
    budgets = inputs[2].content.contracts[0].budgets
    if case == "scope":
        assert "AC_a0_n0__xxx" in str(exc.value)
    elif case == "extra":
        assert f"actions=7，允许 {budgets.min_actions}..{budgets.max_actions}" in str(exc.value)
    elif case == "once":
        expected = f"effectful_once=3 > max_effectful_once={budgets.max_effectful_once}"
        assert expected in str(exc.value)
    elif case == "flags":
        assert f"local_flags=2 > max_local_flags={budgets.max_local_flags}" in str(exc.value)
    elif case == "progress":
        assert "local_progress=2 > 1" in str(exc.value)


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("correct", issues.E_CP_CANDIDATES),
        ("shared", issues.E_CP_CANDIDATES),
        ("consume", issues.E_CP_CONSUME),
        ("shape", issues.E_CP_UNIFORM),
    ],
)
def test_choice_bindings(inputs, case, code):
    contract = next(c for c in inputs[2].content.contracts if "CP_mid" in c.choice_points)
    raw = scene(contract.model_dump(mode="json"))
    first = raw["choice_candidates"][0]
    action = next(a for a in raw["actions"] if a["id"] == first["action"])
    if case == "correct":
        first["is_correct"] = False
    elif case == "shared":
        first["action"] = raw["choice_candidates"][1]["action"]
    elif case == "consume":
        action["outcomes"][0][1]["effects"] = []
    else:
        action["time_cost"] = 2
    with pytest.raises(GateError) as exc:
        generate_scene(contract.scene, *inputs, llm_client=FakeLLMClient([raw]), run_id="r")
    assert exc.value.code == code


def test_survival_duty_and_independent_groups(inputs):
    _, plan, g3 = inputs
    c = g3.content.contracts[0]
    duty = c.must_provide[0].model_copy(update={"survival_safe": True})
    contract = c.model_copy(update={"must_provide": [duty]})
    raw = scene(contract.model_dump(mode="json"))
    stamp = raw["actions"][0]
    stamp["check"] = dict(tag="RQ_lore", risk="low", outcomes_allowed=["success", "failure"])
    failure = dict(stamp["outcomes"][0][1], effects=[])
    stamp["outcomes"].append(["failure", failure])
    with pytest.raises(GateError, match=issues.E_REDUNDANCY):
        validate_expansion(SceneExpansion.model_validate(raw), contract, plan.content, g3.content)
    failure["effects"] = stamp["outcomes"][0][1]["effects"]
    expanded = SceneExpansion.model_validate(raw)
    validate_expansion(expanded, contract, plan.content, g3.content)
    second = duty.model_copy(update={"independent_group": 5})
    contract = contract.model_copy(update={"must_provide": [duty, second]})
    with pytest.raises(GateError, match=issues.E_REDUNDANCY):
        validate_expansion(expanded, contract, plan.content, g3.content)


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("no_exit", issues.E_INTERRUPT_NO_EXIT),
        ("bad_last", issues.E_INTERRUPT_EXIT),
        ("nested", issues.E_NESTED_INTERRUPT),
    ],
)
def test_interrupt(inputs, case, code):
    contract = next(c for c in inputs[2].content.contracts if c.kind == "interrupt")
    raw = scene(contract.model_dump(mode="json"))
    effects = raw["actions"][0]["outcomes"][0][1]["effects"]
    if case == "no_exit":
        for action in raw["actions"]:
            action["enabled_when"] = {"op": "true"}
    elif case == "bad_last":
        effects.pop()
    else:
        effects.insert(0, dict(type="enter_interrupt", scene=contract.scene))
    with pytest.raises(GateError, match=code):
        generate_scene(contract.scene, *inputs, llm_client=FakeLLMClient([raw]), run_id="r")


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("scene", issues.E_REF_MISSING),
        ("action", issues.E_REF_MISSING),
        ("unknown", issues.E_REF_MISSING),
        ("other", issues.E_LOCAL_SCOPE),
        ("local", issues.E_LOCAL_SCOPE),
        ("duplicate", issues.E_ID_DUP),
        ("act", issues.E_ACT_SCOPE),
    ],
)
def test_overlay_references(inputs, expansions, case, code):
    _, plan, g3 = inputs
    patch = dict(
        action="AC_a0_n0__stamp", variants=[dict(when=dict(op="has", k="KN_mark"), seed="戳记")]
    )
    block = dict(
        id="OV_post", scene="SC_a0_n0", when={"op": "true"}, order=0, narration_seed="冷光"
    )
    raw = dict(label_variants=[patch], scene_overlays=[block])
    if case == "scene":
        block["scene"] = "SC_missing"
    elif case == "action":
        patch["action"] = "AC_a0_n0__missing"
    elif case == "unknown":
        block["when"] = dict(op="flag", var="FL_missing", value=True)
    elif case == "other":
        patch["variants"][0]["when"]["k"] = "KN_a0_i__stamp"
    elif case == "local":
        block["id"] = "OV_a0_i__stamp"
    elif case == "duplicate":
        raw["scene_overlays"].append(block)
    else:
        plan = plan.model_copy(deep=True)
        q = plan.content.global_qualities
        q.knowledge[0] = q.knowledge[0].model_copy(update={"act": "AT_other"})
    with pytest.raises(GateError, match=code) as exc:
        generate_overlay(plan, g3, expansions, llm_client=FakeLLMClient([raw]), run_id="r")
    if case == "local":
        assert "OV_a0_n0__xxx" in str(exc.value)


def test_mid_equal_consequences_fail_locally_despite_different_text(inputs):
    contract = next(c for c in inputs[2].content.contracts if "CP_mid" in c.choice_points)
    raw = scene(contract.model_dump(mode="json"))
    ids = {candidate["action"] for candidate in raw["choice_candidates"]}
    for action in raw["actions"]:
        if action["id"] in ids:
            block = action["outcomes"][0][1]
            block["effects"] = [dict(type="set_flag", var="FL_mid", value=True)]
            block["narration_seed"] = action["id"]
    client = FakeLLMClient([raw])
    with pytest.raises(GateError, match=issues.E_CP_MID_NO_EFFECT) as exc:
        generate_scene(contract.scene, *inputs, llm_client=client, run_id="r")
    assert exc.value.issues[0].refs == [contract.scene, "CP_mid"]
    payload = json.loads(client.calls[0].user_prompt)
    assert payload["mid_consume_flags"] == ["FL_mid"]
    assert "4–7" in payload["timing_guidance"]
    assert payload["survival"]["safe_endings"] == ["ED_safe"]


def test_repeated_label_condition_rejected_in_g5(inputs, expansions):
    _, plan, g3 = inputs
    patch = dict(
        action="AC_a0_n0__stamp", variants=[dict(when=dict(op="has", k="KN_mark"), seed="戳记")]
    )
    client = FakeLLMClient([dict(label_variants=[patch, patch])])
    with pytest.raises(GateError, match=issues.E_TEXT_DEAD_VARIANT):
        generate_overlay(plan, g3, expansions, llm_client=client, run_id="r")
    payload = json.loads(client.calls[0].user_prompt)
    assert "KN_mark" in payload["scenes"][0]["visible_variables"]
    assert any(s["candidate_actions"] for s in payload["scenes"])
