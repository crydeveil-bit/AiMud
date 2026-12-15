"""S1 作者视图、编译边界与反事实回归。"""

import json

import pytest
from pydantic import ValidationError

from aimud.compiler.common import GateError
from aimud.compiler.planner.capacity import capacity_options
from aimud.compiler.planner.fixtures import alternate_post, load_intent
from aimud.compiler.planner.semantic import (
    Semantic,
    bind_semantic,
    generate_semantic,
    load_module,
    semantic_parents,
)
from aimud.contracts import issues
from aimud.contracts.pipeline import GenSpec, content_digest
from aimud.llm import FakeLLMClient
from aimud.seeder import sample_seed_card

from .test_engine import CAT, inputs


def offline_semantic(spec: GenSpec, *, alternate: bool = False) -> dict:
    """仅作答桩可读人工意图和样本，编译器的作者输入中没有这些答案。"""
    module = load_module(spec)
    n = len(module.structure.acts)
    if alternate:
        module, intent = alternate_post(module)
    else:
        intent = load_intent(n)
    chars = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥春夏秋冬东南西北风霜雨雪"
    return {
        "title": "交接簿" if alternate else module.meta.title,
        "truth": module.truth.model_dump(mode="json"),
        "intent": intent.model_dump(mode="json"),
        "goals": {
            a.id: q.ask for a, q in zip(module.structure.acts, intent.questions, strict=False)
        },
        "scenes": {
            a.id: [
                f"{chars[i]}室｜{chars[i]}纹门灯｜木凳下压着{chars[i]}字票。"
                for i, s in enumerate(module.scenes)
                if s.act == a.id
            ]
            if n > 1
            else ["长柜上压着半张纸。", "走廊灯下的几排木凳空着。", "窗前的桌边还留着一杯水。"]
            for a in module.structure.acts
        },
        "endings": {
            e.id: next(
                (c.consequence for q in intent.questions for c in q.candidates if c.target == e.id),
                "屋里的灯逐盏熄灭。",
            )
            for e in module.endings
        },
    }


@pytest.mark.parametrize("acts", [1, 3])
def test_author_gets_semantic_slots_only_and_checkpoints_bind_inputs(acts):
    module, request = inputs(acts)
    spec = request.spec
    card = sample_seed_card(spec)
    options = capacity_options(spec, card.content, CAT, acts=acts)
    llm = FakeLLMClient([offline_semantic(spec)])
    env = generate_semantic(spec, card, module, options, llm_client=llm, run_id="semantic")
    assert env.layer == "G1" and env.prompt_version == "S1/intent.v1"
    assert env.parents == semantic_parents(card, module, options)
    assert env.parents != semantic_parents(card, module, options[::-1])
    (call,) = llm.calls
    assert call.tier == "strong"
    brief = json.loads(call.user_prompt)
    assert brief["seed_card"] == card.content.model_dump(mode="json")
    assert brief["space_families"] == [c.family for c in options]
    assert brief["questions"][0]["materials"]
    assert module.meta.title not in call.user_prompt
    assert all(f.statement not in call.user_prompt for f in module.truth.facts)
    for forbidden in (
        "Condition",
        "Effect",
        "consume_flag",
        "visible_when",
        "enabled_when",
        "is_correct",
        "grant_knowledge",
        "clock_cmp",
        "AC_",
        "SC_",
    ):
        assert forbidden not in call.user_prompt
        assert forbidden not in json.dumps(call.schema.model_json_schema())


def test_model_does_not_own_actions_or_solved_order():
    module, request = inputs(1)
    before = content_digest(module)
    spec = request.spec
    card = sample_seed_card(spec).content
    raw = offline_semantic(spec, alternate=True)
    # 候选换名且正确项也改名，绝不依赖结构原件的 value。
    for q in raw["intent"]["questions"]:
        q["answer"] = "day"
        q["candidates"][0]["value"] = "day"
        obs = q["observations"][0]
        for key in ("cells", "shifts"):
            obs[key]["day"] = obs[key].pop("east")
    story = Semantic.model_validate(raw)
    bound = bind_semantic(module, story, spec, card)
    assert content_digest(module) == before
    assert bound.meta.title == "交接簿"
    assert bound.meta.genre_shell == card.genre_shell
    assert bound.truth != module.truth
    assert bound.truth == story.truth
    assert bound.qualities.knowledge[0].note == story.intent.questions[0].observations[0].claim
    labels = {a.id: a for s in bound.scenes for a in s.actions}
    for q, cp in zip(
        story.intent.questions, bound.structure.archetype_data.choice_points, strict=True
    ):
        assert [c.value for c in cp.candidates if c.is_correct] == ["day"]
        for c in cp.candidates:
            author = next(x for x in q.candidates if x.value == c.value)
            a = labels[c.action]
            assert author.proposition in a.label[0].seed
            assert author.consequence == a.outcomes[0][1].narration_seed
            assert author.plausible_because not in a.label[0].seed
    for q in raw["intent"]["questions"]:
        q["candidates"].reverse()
    assert bind_semantic(module, Semantic.model_validate(raw), spec, card) == bound


@pytest.mark.parametrize("attack", ["condition", "effect", "action", "object_seed"])
def test_llm_rejects_mechanical_decisions_even_nested(attack):
    module, request = inputs(1)
    raw = offline_semantic(request.spec)
    first = raw["intent"]["questions"][0]["candidates"][0]
    if attack == "condition":
        first["visible_when"] = {"op": "true"}
    elif attack == "effect":
        first["effects"] = [{"type": "end_scenario", "ending": "ED_true"}]
    elif attack == "action":
        first["action"] = "AC_a0_n1__east"
    else:
        raw["goals"][module.structure.acts[0].id] = {"op": "true"}
    with pytest.raises(ValidationError):
        Semantic.model_validate(raw)


def test_schema_retries_use_same_author_brief():
    module, request = inputs(1)
    spec = request.spec
    card = sample_seed_card(spec)
    options = capacity_options(spec, card.content, CAT, acts=1)
    good = offline_semantic(spec)
    bad = {**good, "effects": [{"type": "set_flag", "var": "FL_mid", "value": True}]}
    llm = FakeLLMClient([bad, good])
    env = generate_semantic(spec, card, module, options, llm_client=llm, run_id="retry")
    assert env.content == Semantic.model_validate(good)
    assert [call.attempt for call in llm.calls] == [1, 2]
    assert "FL_mid" not in llm.calls[1].user_prompt


@pytest.mark.parametrize(
    "fault, code",
    [
        ("missing_goal", issues.E_REF_MISSING),
        ("missing_fact", issues.E_REF_MISSING),
        ("duplicate", issues.E_CP_COUNT),
        ("extra_observation", issues.E_CP_UNINFERABLE),
        ("wrong_claim", issues.E_FACT_CONFLICT),
        ("wrong_proof", issues.E_CP_UNINFERABLE),
        ("wrong_candidate", issues.E_CP_CANDIDATES),
        ("wrong_anchor", issues.E_REF_MISSING),
        ("wrong_ending", issues.E_CP_FINAL_NO_EFFECT),
    ],
)
def test_shape_and_proof_rejected_before_commit(fault, code):
    module, request = inputs(1)
    spec = request.spec
    raw = offline_semantic(spec)
    q = raw["intent"]["questions"][0]
    obs = q["observations"][0]
    if fault == "missing_goal":
        raw["goals"].clear()
    elif fault == "missing_fact":
        raw["truth"]["facts"].clear()
    elif fault == "duplicate":
        raw["intent"]["questions"].append(q)
    elif fault == "extra_observation":
        q["observations"].append({**obs, "knowledge": "KN_other"})
    elif fault == "wrong_claim":
        obs["claim"] = "同一观察，另一种说法。"
    elif fault == "wrong_proof":
        obs["cells"]["west"]["relation"] = "unknown"
    elif fault == "wrong_candidate":
        q["candidates"].append(q["candidates"][0])
    elif fault == "wrong_anchor":
        spec = spec.model_copy(update={"world_anchors": ["缺席的世界锚点"]})
    elif fault == "wrong_ending":
        raw["intent"]["questions"][-1]["candidates"][1]["target"] = "ED_true"
    card = sample_seed_card(spec)
    options = capacity_options(spec, card.content, CAT, acts=1)
    with pytest.raises(GateError) as exc:
        generate_semantic(
            spec, card, module, options, llm_client=FakeLLMClient([raw]), run_id="bad"
        )
    assert exc.value.code == code


@pytest.mark.parametrize("acts", [1, 3])
def test_actor_order_cannot_change_joint_layout(acts):
    from aimud.compiler.planner.semantic import planning_intent

    module, request = inputs(acts)
    raw = offline_semantic(request.spec)
    intent = Semantic.model_validate(raw).intent
    raw["intent"]["questions"].reverse()
    for q in raw["intent"]["questions"]:
        q["candidates"].reverse()
        q["observations"].reverse()
    reversed_intent = Semantic.model_validate(raw).intent
    assert planning_intent(module, intent) == planning_intent(module, reversed_intent)


@pytest.mark.parametrize("missing", ["retreat", "hidden", "investigate"])
def test_invalid_cross_act_pledge_never_becomes_a_checkpoint(missing):
    module, request = inputs(3)
    raw = offline_semantic(request.spec)
    q = raw["intent"]["questions"][0]
    code = issues.E_CP_CROSS_ACT
    if missing == "hidden":
        q["candidates"][2]["target"] = "ED_safe"
        code = issues.E_DEAD_ENDING
    elif missing == "retreat":
        q["candidates"][0].update(outcome="end", branch=None, target="ED_safe")
    else:
        q["candidates"][1]["branch"] = "retreat"
    with pytest.raises(GateError) as exc:
        bind_semantic(
            module,
            Semantic.model_validate(raw),
            request.spec,
            sample_seed_card(request.spec).content,
        )
    assert exc.value.code == code


@pytest.mark.parametrize("acts", [1, 3])
def test_invalid_semantic_text_is_repaired_before_structural_binding(acts):
    module, request = inputs(acts)
    spec = request.spec
    card = sample_seed_card(spec)
    options = capacity_options(spec, card.content, CAT, acts=acts)
    bad = offline_semantic(spec)
    bad["intent"]["questions"][0]["ask"] = "恶意\t原文"
    good = offline_semantic(spec)
    client = FakeLLMClient([bad, good])
    generated = generate_semantic(spec, card, module, options, llm_client=client, run_id="s1")
    assert len(client.calls) == 2 and issues.E_TEXT_CHARS in client.calls[1].user_prompt
    assert "恶意" not in client.calls[1].user_prompt
    assert generated.content == Semantic.model_validate(good)
    good["truth"]["agenda"] = " "
    with pytest.raises(GateError, match=issues.E_SEED_EMPTY):
        bind_semantic(module, Semantic.model_validate(good), spec, card.content)
