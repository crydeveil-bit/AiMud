"""四幕选项必须走正式 S1 绑定、规划和发布预览，且不能污染三幕检查点。"""

import json

import pytest

from aimud.compiler.common import GateError
from aimud.compiler.planner.capacity import capacity_options
from aimud.compiler.planner.engine import Request, plan
from aimud.compiler.planner.semantic import (
    bind_semantic,
    generate_semantic,
    load_module,
    planning_intent,
    semantic_parents,
)
from aimud.contracts import issues
from aimud.contracts.pipeline import GenSpec
from aimud.llm import FakeLLMClient
from aimud.seeder import sample_seed_card

from .test_engine import CAT
from .test_semantic import offline_semantic


@pytest.mark.parametrize(
    "scale, count", [("small", 4), ("medium", 1), ("medium", 2), ("medium", 5)]
)
def test_wrong_module_request_fails_before_s1(scale, count):
    spec = GenSpec(scale=scale, difficulty="D2", seed=1, catalog_version=CAT.version)
    with pytest.raises(GateError) as exc:
        load_module(spec, acts=count)
    assert exc.value.code == issues.E_DIM_LIMIT


def four_story(spec):
    """重用三幕离线剧情，将末幕布景按同一场景身份拆成两幕。"""
    base, module = load_module(spec), load_module(spec, acts=4)
    raw = offline_semantic(spec)
    raw["goals"]["AT_print"] = raw["goals"]["AT_hall"]
    raw["goals"]["AT_hall"] = "核对门口的工种记录。"
    by_scene = {
        s.id: text
        for act, rows in raw["scenes"].items()
        for s, text in zip((room for room in base.scenes if room.act == act), rows, strict=True)
    }
    raw["scenes"] = {
        act.id: [by_scene[s.id] for s in module.scenes if s.act == act.id]
        for act in module.structure.acts
    }
    return raw


def test_four_act_model_brief_to_real_structural_preview():
    spec = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CAT.version)
    card = sample_seed_card(spec)
    base = load_module(spec)
    module = load_module(spec, acts=4)
    assert base == load_module(spec, acts=3)
    assert len(module.structure.acts) == 4
    options = capacity_options(spec, card.content, CAT, acts=4)
    fake = FakeLLMClient([four_story(spec)])
    result = generate_semantic(spec, card, module, options, llm_client=fake, run_id="four")
    assert result.parents != semantic_parents(card, base, options)
    (call,) = fake.calls
    brief = json.loads(call.user_prompt)
    assert list(map(len, brief["rooms"].values())) == [10, 10, 5, 5]
    assert brief["rooms"]["AT_hall"] == [None] * 5
    assert "CP_role" in brief["rooms"]["AT_print"]
    assert brief["material_acts"]["KN_duties"] == "AT_hall"
    assert brief["material_acts"]["KN_hand"] == "AT_print"
    assert "SC_" not in call.user_prompt and "AC_" not in call.user_prompt
    bound = bind_semantic(module, result.content, spec, card.content)
    assert [i.name for i in bound.qualities.items] == ["值班室铜钥匙", "复写纸"]
    assert "相纸" not in bound.qualities.tiered[0].note
    request = Request(spec, planning_intent(module, result.content.intent), True)
    planned = plan(bound, request, CAT, seed_card=card.content)
    assert planned.passed, planned.summary()
    assert planned.attempts[-1].m2 == planned.attempts[-1].m3 == "pass"
    assert len(planned.product.content.structure.acts) == 4
    assert "KN_duties" in planned.product.content.structure.acts[2].interface_vars


def test_summary_failure_reserves_a_tick_without_overcorrecting():
    spec = GenSpec(scale="medium", difficulty="D2", seed=5, catalog_version=CAT.version)
    module = load_module(spec, acts=4)
    from aimud.compiler.planner.semantic import Semantic

    story = Semantic.model_validate(four_story(spec))
    card = sample_seed_card(spec).content
    bound = bind_semantic(module, story, spec, card)
    result = plan(
        bound, Request(spec, planning_intent(module, story.intent), True), CAT, seed_card=card
    )
    assert result.passed
    first, fixed = result.attempts
    assert issues.E_SUMMARY_UNDELIVERED in first.codes and first.layout.slack == 1
    assert fixed.m2 == fixed.m3 == "pass" and fixed.layout.slack == 0
    assert first.layout.offset == fixed.layout.offset
