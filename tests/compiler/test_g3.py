"""G3 的拓扑、线索途径、入口与预算在调用语义模型前已经确定。"""

import json
from copy import deepcopy
from dataclasses import replace

import pytest

from aimud.archetypes.planning import required_redundancy, verify_contract_redundancy
from aimud.compiler.common import GateError
from aimud.compiler.g1_truth import generate_truth
from aimud.compiler.g2_macro import generate_macro
from aimud.compiler.g3_skeleton import build_topology_skeleton, generate_g3
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE
from aimud.contracts.enums import SceneKind
from aimud.contracts.pipeline import MacroPlan
from aimud.llm import FakeLLMClient, StructuredOutputError
from aimud.seeder import sample_seed_card

from .sample import CATALOG, SPEC, macro, respond


def _medium():
    """第二幕传递摘要给终幕，两个后续幕均有绑定入口的换幕事件。"""
    data = macro()
    hall = data["acts"][0]
    desk = dict(
        deepcopy(hall),
        id="AT_desk",
        order=1,
        interface_vars=["KN_sum"],
        entry_slots=[dict(slot_id="front", purpose="前台"), dict(slot_id="back", purpose="后台")],
    )
    archive = dict(
        deepcopy(hall),
        id="AT_archive",
        order=2,
        entry_slots=[dict(slot_id="SC_archive", purpose="档案室")],
    )
    data["acts"] = [hall, desk, archive]
    original = data["global_events"]
    data["global_events"] = []
    for act in data["acts"]:
        act.update(scene_budget=(6, 11), action_budget=(60, 110))
        for tick, event in zip(act["ticks"], original, strict=True):
            name = f"EV_a{act['order']}_t{tick['tick']}"
            tick["events"] = [name]
            data["global_events"].append(dict(event, id=name, act=act["id"]))
    for index, act, entry in ((4, "AT_desk", "SC_back"), (9, "AT_archive", "SC_archive")):
        data["global_events"][index]["effects"] = [dict(type="advance_act", act=act, entry=entry)]
    materials = ["KN_red", "KN_blue"]
    q = data["global_qualities"]
    for key in [*materials, "KN_sum"]:
        q["knowledge"].append(dict(id=key, act="AT_desk", note="封签", fact_refs=["FC_mark"]))
    q["knowledge"][-1]["summary_of"] = materials
    data["global_events"].append(
        dict(
            id="EV_sum",
            kind="conditional",
            act="AT_desk",
            trigger_mode="once",
            when={"op": "all", "args": [{"op": "has", "k": key} for key in materials]},
            effects=[{"type": "grant_knowledge", "k": "KN_sum"}],
            narration_seed="核对",
            text_variants=[
                {"when": {"op": "at_scene", "scene": "SC_front"}, "seed": "前台"},
                {"seed": "封签"},
            ],
        )
    )
    q["flags"][1]["act"] = "AT_archive"
    q["flags"].append(dict(id="FL_desk", act="AT_desk", reversible=False, note="已收"))
    mid, final = data["choice_points"]
    final.update(act="AT_archive", infer_from=["CN_sum"])
    data["choice_points"].insert(
        1, dict(mid, id="CP_desk", act="AT_desk", consume_flag="FL_desk", infer_from=["CN_sum"])
    )
    data["conclusions"].append(
        dict(id="CN_sum", statement="两封回信。", fact_refs=["FC_mark"], support_sets=[["KN_sum"]])
    )
    data["survival"]["steps"].append(
        dict(act="AT_archive", description="对照封签", required_knowledge=["KN_sum"])
    )
    return data


def _build(data, scale=SMALL_SCALE, space="ring", seed=1):
    card = sample_seed_card(SPEC).content.model_copy(update={"spatial_structure": space})
    return build_topology_skeleton(seed, card, MacroPlan.model_validate(data), scale)


@pytest.mark.parametrize("rev_left", [0, 1])
def test_local_flags_respect_remaining_reversible_budget(rev_left):
    data = macro()
    act = data["acts"][0]["id"]
    flags = data["global_qualities"]["flags"]
    assert SMALL_SCALE.max_irreversible_flags - len(flags) > rev_left
    flags.extend(
        dict(id=f"FL_switch{i}", act=act, reversible=True, note="开关")
        for i in range(SMALL_SCALE.max_reversible_flags - rev_left)
    )
    contracts = [c for c in _build(data).contracts if c.act == act]
    assert sum(c.budgets.max_local_flags for c in contracts) == rev_left


@pytest.mark.parametrize("space", ["linear", "hub_spoke", "ring", "layered", "open"])
@pytest.mark.parametrize("medium", [False, True])
def test_repeatable_connected_and_independent(space, medium):
    data, scale = (_medium(), MEDIUM_SCALE) if medium else (macro(), SMALL_SCALE)
    plan = MacroPlan.model_validate(data)
    g3 = _build(data, scale, space)
    assert g3.model_dump_json() == _build(data, scale, space).model_dump_json()
    assert scale.scenes[0] <= len(g3.contracts) <= scale.scenes[1]
    assert sum(c.budgets.min_actions for c in g3.contracts) >= scale.actions[0]
    assert sum(c.budgets.max_actions for c in g3.contracts) <= scale.actions[1]
    by_scene = {c.scene: c for c in g3.contracts}
    bindings = g3.bound_macro.entry_slot_bindings
    assert sorted(k for c in g3.contracts for k in c.choice_points) == sorted(
        cp.id for cp in plan.choice_points
    )
    for act in plan.acts:
        scenes = [c for c in g3.contracts if c.act == act.id]
        assert act.scene_budget[0] <= len(scenes) <= act.scene_budget[1]
        assert sum(c.budgets.max_effectful_once for c in scenes) <= scale.max_effectful_once
        assert sum(c.kind == SceneKind.interrupt for c in scenes) == 1
        # 每个普通场景均能到达幕内全部场景，包括打断；打断的返回由解释器维护。
        for origin in scenes:
            if origin.kind == SceneKind.interrupt:
                assert not origin.exits and not origin.choice_points
                continue
            visited = set()
            pending = [origin.scene]
            while pending:
                current = pending.pop()
                if current in visited:
                    continue
                visited.add(current)
                for e in by_scene[current].exits:
                    if e.advances_act:
                        assert by_scene[e.target_scene].act == plan.acts[act.order + 1].id
                        assert e.target_scene in bindings.values()
                    else:
                        pending.append(e.target_scene)
            assert visited == {s.scene for s in scenes}
        normal = [c for c in scenes if c.kind == SceneKind.normal]
        degrees = [
            sum(
                e.advances_act is None and by_scene[e.target_scene].kind == SceneKind.normal
                for e in c.exits
            )
            for c in normal
        ]
        if space == "linear":
            assert degrees == [1, *([2] * (len(normal) - 2)), 1]
        elif space == "hub_spoke":
            assert degrees == [len(normal) - 1, *([1] * (len(normal) - 1))]
        elif space == "ring":
            assert set(degrees) == {2}
        elif space == "layered":
            assert max(degrees) == 3 and sum(degrees) == 2 * (len(normal) - 1)
        else:
            assert set(degrees) == {4}

    needed = required_redundancy(plan, scale)
    assert verify_contract_redundancy(g3.contracts, needed) == []
    for key, count in needed.items():
        providers = [c for c in g3.contracts if any(d.target_id == key for d in c.must_provide)]
        assert len(providers) == count
        assert all(
            c.act == next(k.act for k in plan.global_qualities.knowledge if k.id == key)
            for c in providers
        )


@pytest.mark.parametrize("seed", [0, 1, 2, 42])
@pytest.mark.parametrize("minimum", [48, 60])
def test_scene_count_uses_fitted_action_minimum(seed, minimum):
    data = macro()
    data["acts"][0].update(scene_budget=[8, 10], action_budget=[minimum, 78])
    contracts = _build(data, seed=seed).contracts
    assert len(contracts) == 10
    assert all(c.budgets.min_actions == 6 and c.budgets.max_actions == 7 for c in contracts)


@pytest.mark.parametrize("minimum", [60, 70])
def test_tight_scene_limit_still_honors_action_total(minimum):
    data = macro()
    data["acts"][0].update(scene_budget=[8, 8], action_budget=[minimum, 78])
    contracts = _build(data).contracts
    assert len(contracts) == 8
    assert sum(c.budgets.min_actions for c in contracts) == minimum
    assert sum(c.budgets.max_actions for c in contracts) == minimum
    if minimum == 60:
        assert all(c.budgets.max_actions <= 7 for c in contracts if not c.choice_points)


def test_high_degree_hub_keeps_required_capacity():
    data = macro()
    data["acts"][0].update(scene_budget=[8, 10], action_budget=[60, 78])
    contracts = _build(data, space="hub_spoke").contracts
    hub = contracts[0]
    assert hub.budgets.min_actions >= len(hub.exits) > 7
    assert all(c.budgets.max_actions <= 7 for c in contracts[1:])
    assert sum(c.budgets.max_actions for c in contracts) <= 78


def test_ring_checkpoint_for_offline_compile():
    g3 = _build(macro())
    assert len(g3.contracts) == 11
    assert all(c.budgets.min_actions == c.budgets.max_actions == 6 for c in g3.contracts)
    assert g3.contracts[1].choice_points == ["CP_mid"]
    assert g3.contracts[4].choice_points == ["CP_final"]
    assert [i for i, c in enumerate(g3.contracts) if c.must_provide] == [0, 2, 3]
    assert g3.bound_macro.entry_slot_bindings == {"lobby": g3.contracts[0].scene}


def test_binds_slots_recursively_and_reserves_safe_summary_materials():
    data = _medium()
    data["acts"][0]["scene_budget"] = [2, 2]
    g3 = _build(data, MEDIUM_SCALE)
    bound = g3.bound_macro
    first, second = bound.bound_global_events[4], bound.bound_global_events[9]
    assert first.act is second.act is None
    assert first.effects[-1].entry == bound.entry_slot_bindings["back"]
    assert second.effects[-1].entry == bound.entry_slot_bindings["SC_archive"]
    event = bound.bound_global_events[-1]
    assert event.act == "AT_desk"
    assert event.text[0].when.scene == bound.entry_slot_bindings["front"]
    assert data["global_events"][4]["effects"][0]["entry"] == "SC_back"
    duties = [p for c in g3.contracts for p in c.must_provide]
    assert {d.target_id for d in duties if d.survival_safe} == {"KN_red", "KN_blue"}
    assert all(d.target_id != "KN_sum" for d in duties)
    assert {d.independent_group for d in g3.contracts[0].must_provide} == {0, 1, 2}


@pytest.mark.parametrize(
    "problem,code",
    [
        ("duplicate", issues.E_ID_DUP),
        ("missing", issues.E_REF_MISSING),
        ("wrong_act", issues.E_ACT_ADVANCE),
        ("budget", issues.E_DIM_LIMIT),
    ],
)
def test_invalid_binding_or_budget_fails_before_model(problem, code):
    data = _medium()
    if problem == "duplicate":
        data["acts"][1]["entry_slots"][0]["slot_id"] = "lobby"
    elif problem == "missing":
        data["global_events"][4]["effects"][0]["entry"] = "SC_missing"
    elif problem == "wrong_act":
        data["global_events"][4]["effects"][0]["entry"] = "SC_archive"
    else:
        data["acts"][0]["action_budget"] = (300, 300)
    with pytest.raises(GateError, match=code):
        _build(data, MEDIUM_SCALE)


@pytest.fixture
def inputs():
    card = sample_seed_card(SPEC)
    args = dict(llm_client=FakeLLMClient(respond), run_id="g3")
    truth = generate_truth(SPEC, card, **args)
    plan = generate_macro(SPEC, card, truth, CATALOG, SMALL_SCALE, **args)
    return SPEC, card, truth, plan, SMALL_SCALE


def test_only_semantics_are_model_owned(inputs):
    def callback(req):
        assert req.tier == "mid" and req.prompt_version == "G3/semantics.v1"
        assert json.loads(req.user_prompt)["feedback"] == "核对邮柜"
        rows = respond(req)["scenes"]
        rows[0].update(interactables=["EN_stamp"], tone_beat="unease")
        return {"scenes": rows[::-1]}

    result = generate_g3(
        *inputs, llm_client=FakeLLMClient(callback), run_id="g3", feedback="核对邮柜"
    )
    assert result.parents == [x.content_hash for x in inputs[1:4]]
    original = _build(macro())
    assert result.content.bound_macro == original.bound_macro
    assert result.content.contracts[0].interactables == ["EN_stamp"]
    semantic = {"summary", "tone_beat", "related_facts", "must_not_reveal", "interactables"}
    assert [c.model_dump(exclude=semantic) for c in result.content.contracts] == [
        c.model_dump(exclude=semantic) for c in original.contracts
    ]


@pytest.mark.parametrize(
    "bad,code",
    [
        ("omitted", issues.E_STRUCTURE),
        ("duplicate", issues.E_STRUCTURE),
        ("entity", issues.E_REF_MISSING),
        ("fact", issues.E_REF_MISSING),
        ("blank", issues.E_TEXT_EMPTY),
    ],
)
def test_semantic_output_validation(inputs, bad, code):
    def callback(req):
        rows = respond(req)["scenes"]
        if bad == "omitted":
            rows.pop()
        elif bad == "duplicate":
            rows[-1] = rows[0]
        elif bad == "entity":
            rows[0]["interactables"] = ["EN_unknown"]
        elif bad == "fact":
            rows[0]["must_not_reveal"] = ["FC_unknown"]
        else:
            rows[0]["summary"] = " "
        return {"scenes": rows}

    with pytest.raises(GateError, match=code):
        generate_g3(*inputs, llm_client=FakeLLMClient(callback), run_id="g3")


def test_cannot_change_exits_even_with_valid_scene_id(inputs):
    def callback(req):
        # L0 重试时换行追加错误路径；忽略反馈并持续越权。
        payload = respond(replace(req, user_prompt=req.user_prompt.split("\n", 1)[0]))
        payload["scenes"][0]["exits"] = []
        return payload

    with pytest.raises(StructuredOutputError):
        generate_g3(*inputs, llm_client=FakeLLMClient(callback), run_id="g3")


def test_impossible_menu_entity_rejected_before_g4(inputs):
    spec, card, truth, plan, scale = inputs
    entity = next(e for e in truth.content.entities if e.id == "EN_stamp")
    prefs = spec.content_prefs.model_copy(
        update={"banned_elements": [entity.name, *entity.aliases]}
    )
    spec = spec.model_copy(update={"content_prefs": prefs})

    def answer(req):
        assert "EN_stamp" in json.loads(req.user_prompt)["unavailable_interactables"]
        data = respond(req)
        data["scenes"][0]["interactables"] = ["EN_stamp"]
        return data

    with pytest.raises(GateError, match=issues.E_INTERACTABLE_UNCOVERED):
        generate_g3(spec, card, truth, plan, scale, llm_client=FakeLLMClient(answer), run_id="g3")
