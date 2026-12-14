"""G2/G4/G5 预检只排除物理不可能的分支，保留有合法见证的边界。"""

from copy import deepcopy

import pytest
from pydantic import TypeAdapter

from aimud.compiler import GateError, generate_overlay, merge_structural
from aimud.compiler.g2_macro import _check_crossings
from aimud.compiler.g4_scene import validate_expansion
from aimud.compiler.preflight import bounds, check_sources, possible
from aimud.contracts import issues
from aimud.contracts.conditions import Condition
from aimud.contracts.pipeline import DraftEvent, MacroPlan, SceneExpansion
from aimud.llm import FakeLLMClient

from .sample import SPEC, end, macro, scene, variants
from .test_flow import layers
from .test_g1_g2 import _generate


def clock(cmp, value):
    return dict(op="clock_cmp", cmp=cmp, value=value)


def flag(value=True, var="FL_final"):
    return dict(op="flag", var=var, value=value)


def conditional(when, effects=None):
    return dict(
        id="EV_watch",
        kind="conditional",
        act="AT_hall",
        trigger_mode="once",
        when=when,
        effects=effects or [],
        narration_seed="门铃",
        text_variants=variants("门铃"),
    )


def tier(initial=0, *, polarity=None, bound=False):
    data = dict(
        id="CS_cost",
        kind="cost",
        cost_class="CC_mind",
        initial=initial,
        note="代价",
        tiers=[dict(index=i, name=str(i)) for i in range(3)],
        cross_events=[],
    )
    if bound:
        data["entry_binding"] = "erosion"
    if polarity:
        del data["cost_class"]
        data.update(id="DP_trust", kind="disposition", disp_class="DC_folk", polarity=polarity)
    return data


def crossing(plan, definition, level, direction):
    eid = f"EV_cross_{direction}"
    definition["cross_events"].append(dict(tier=level, direction=direction, event=eid))
    plan["global_events"].append(
        dict(plan["global_events"][0], id=eid, kind="tier_cross", act=None, effects=[])
    )


@pytest.mark.parametrize(
    "when",
    [
        clock("ge", 5),
        clock("gt", 4),
        clock("eq", 8),
        clock("lt", 0),
        dict(op="progress_cmp", var="PG_lamp", cmp="gt", value=1),
        dict(op="item_cmp", var="IT_key", cmp="eq", value=2),
        dict(op="tier_cmp", var="CS_cost", cmp="ge", value=3),
        dict(op="tier_cmp", var="CS_cost", cmp="lt", value=1),
        dict(op="not", arg=clock("lt", 5)),
        dict(op="all", args=[clock("ge", 3), clock("lt", 3)]),
        dict(op="any", args=[clock("ge", 5), clock("lt", 0)]),
    ],
)
def test_g2_impossible_event(when):
    plan = deepcopy(macro())
    q = plan["global_qualities"]
    q["items"] = [dict(id="IT_key", act="AT_hall", initial=0, max=1, name="钥匙", note="旧")]
    q["tiered"] = [tier(initial=1)]
    plan["global_events"].append(conditional(when))
    with pytest.raises(GateError, match=issues.E_DEAD_EVENT) as error:
        _generate(plan)
    assert error.value.issues[0].refs == ["EV_watch"]
    assert "clock=0..4" in str(error.value)


@pytest.mark.parametrize(
    "when",
    [
        clock("ge", 4),
        clock("lt", 12),
        clock("ne", 5),
        dict(op="not", arg=clock("ge", 5)),
        dict(op="any", args=[clock("gt", 10), flag(True, "FL_mid")]),
    ],
)
def test_g2_feasible_branches_survive(when):
    plan = macro()
    plan["global_events"].append(conditional(when))
    assert _generate(plan)


@pytest.mark.parametrize("owner", ["tick", "conditional", "ending", "cross"])
def test_event_and_ending_sample_times(owner):
    plan = deepcopy(macro())
    nodes = plan["global_events"]
    target = nodes[-1]
    if owner == "ending":
        target = plan["endings"][0]
    if owner == "conditional":
        target = conditional(clock("gt", 0))
        nodes.append(target)
    if owner == "cross":
        cost = tier()
        plan["global_qualities"]["tiered"] = [cost]
        crossing(plan, cost, 1, "up")
        target = nodes[-1]
    target["text_variants"] = [
        dict(when=clock("eq", 4 if owner == "conditional" else 5), seed="格满"),
        *variants("未满"),
    ]
    assert _generate(plan)
    target["text_variants"][0]["when"] = clock("ge", 5 if owner == "conditional" else 6)
    with pytest.raises(GateError, match=issues.E_TEXT_DEAD_VARIANT):
        _generate(plan)


@pytest.mark.parametrize("start,level,direction", [(0, 1, "down"), (1, 1, "up"), (2, 1, "up")])
def test_impossible_cost_crossing(start, level, direction):
    plan = deepcopy(macro())
    cost = tier(start)
    plan["global_qualities"]["tiered"] = [cost]
    crossing(plan, cost, level, direction)
    with pytest.raises(GateError, match=issues.E_DEAD_EVENT):
        _generate(plan)


@pytest.mark.parametrize("polarity", ["positive_up", "negative_up"])
def test_disposition_can_cross_in_both_directions(polarity):
    plan = deepcopy(macro())
    disp = tier(polarity=polarity)
    plan["global_qualities"]["tiered"] = [disp]
    crossing(plan, disp, 1, "up")
    crossing(plan, disp, 1, "down")
    assert _generate(plan)


def test_entry_band_can_start_below_configured_cost():
    plan = deepcopy(macro())
    cost = tier(initial=2, bound=True)
    plan["global_qualities"]["tiered"] = [cost]
    crossing(plan, cost, 1, "up")
    # 正式小档不允许入口绑定，这里只验证跨档预检使用实际开局下界。
    parsed = MacroPlan.model_validate(plan)
    _check_crossings(parsed)
    assert bounds(4, parsed.global_qualities)["CS_cost"] == (0, 2)


@pytest.mark.parametrize("kind", ["tick", "conditional", "cross", "any"])
def test_global_true_end_bypass(kind):
    plan = deepcopy(macro())
    if kind == "cross":
        cost = tier()
        plan["global_qualities"]["tiered"] = [cost]
        crossing(plan, cost, 1, "up")
    elif kind != "tick":
        cond = dict(op="any", args=[flag(), clock("ge", 0)]) if kind == "any" else flag(False)
        plan["global_events"].append(conditional(cond))
    plan["global_events"][-1]["effects"] = [end("true")]
    with pytest.raises(GateError, match=issues.E_CP_FINAL_BYPASS):
        _generate(plan)


def test_g2_reminds_but_allows_nonterminal_final_handoff():
    plan = macro()
    plan["global_events"].append(conditional(dict(op="not", arg=flag(False)), [end("true")]))
    with pytest.warns(RuntimeWarning, match="end_scenario"):
        assert _generate(plan)


@pytest.fixture(scope="module")
def compiled():
    return layers()


def _scene(compiled, final=False):
    _, _, plan, graph, _, _ = compiled
    contract = (
        next(c for c in graph.content.contracts if "CP_final" in c.choice_points)
        if final
        else graph.content.contracts[0]
    )
    raw = deepcopy(scene(contract.model_dump(mode="json")))

    def run():
        validate_expansion(
            SceneExpansion.model_validate(raw), contract, plan.content, graph.content
        )

    return raw, run


def local_event(when, effects=None):
    return dict(
        id="EV_a0_n0__watch",
        kind="conditional",
        trigger_mode="once",
        when=dict(op="all", args=[dict(op="at_scene", scene="SC_a0_n0"), when]),
        effects=effects or [],
        narration_seed="门铃",
        text=variants("门铃"),
    )


@pytest.mark.parametrize(
    "where,code",
    [
        ("visible", issues.E_DEAD_ACTION),
        ("enabled", issues.E_GREY_FOREVER),
        ("contradiction", issues.E_GREY_FOREVER),
        ("event", issues.E_DEAD_EVENT),
        ("label", issues.E_TEXT_DEAD_VARIANT),
        ("outcome", issues.E_TEXT_DEAD_VARIANT),
        ("first_visit", issues.E_TEXT_DEAD_VARIANT),
        ("revisit", issues.E_TEXT_DEAD_VARIANT),
        ("event_text", issues.E_TEXT_DEAD_VARIANT),
        ("local", issues.E_DEAD_ACTION),
    ],
)
def test_scene_guards_and_variants(compiled, where, code):
    raw, run = _scene(compiled)
    action = raw["actions"][-1]
    bad = dict(when=clock("ge", 5), seed="越界")
    if where in ("visible", "enabled"):
        action[where + "_when"] = bad["when"]
    elif where == "local":
        raw["local_qualities"]["progress"] = [
            dict(id="PG_a0_n0__p", min=1, max=2, initial=1, note="进度")
        ]
        action["visible_when"] = dict(op="progress_cmp", var="PG_a0_n0__p", cmp="lt", value=1)
    elif where == "contradiction":
        action["visible_when"] = flag(True)
        action["enabled_when"] = flag(False)
    elif where == "event":
        raw["local_events"] = [local_event(bad["when"])]
    elif where == "event_text":
        ev = local_event(flag())
        ev["text"].insert(0, dict(when=flag(False), seed="相反"))
        raw["local_events"] = [ev]
    elif where == "label":
        action["label"].insert(0, bad)
    elif where == "outcome":
        action["outcomes"][0][1]["text"].insert(0, bad)
    else:
        raw[where + "_variants"].insert(0, bad)
    with pytest.raises(GateError, match=code):
        run()


@pytest.mark.parametrize("where", ["ordinary", "final_other", "wrong", "same", "local", "any"])
def test_final_ownership(compiled, where):
    raw, run = _scene(compiled, where in {"final_other", "wrong", "same"})
    members = {c["action"]: c["is_correct"] for c in raw["choice_candidates"]}
    actions = raw["actions"]
    if where == "local":
        raw["local_events"] = [local_event(clock("ge", 1), [end("true")])]
    elif where == "same":
        for a in actions:
            if a["id"] in members:
                a["outcomes"][0][1]["effects"] = [end("fail")]
    else:
        if where == "wrong":
            a = next(x for x in actions if members.get(x["id"]) is False)
        else:
            a = next(x for x in actions if x["id"] not in members)
        if where == "any":
            a["enabled_when"] = dict(op="any", args=[flag(), clock("ge", 0)])
        effects = a["outcomes"][0][1]["effects"]
        if where == "wrong":
            effects[-1] = end("true")
        else:
            effects.append(end("true"))
    code = issues.E_CP_FINAL_NO_EFFECT if where == "same" else issues.E_CP_FINAL_BYPASS
    with pytest.raises(GateError, match=code):
        run()


def test_legacy_guarded_true_end_and_disabled_label(compiled):
    raw, run = _scene(compiled)
    action = raw["actions"][-1]
    action["enabled_when"] = dict(op="all", args=[flag(), clock("ge", 1)])
    action["label"].insert(0, dict(when=flag(False), seed="尚未完成"))
    action["outcomes"][0][1]["effects"].append(end("true"))
    run()


@pytest.mark.parametrize("mode", ["overlay", "label", "hidden"])
def test_g5_conditions(compiled, mode):
    _, _, plan, graph, parts, _ = compiled
    cond = clock("ge", 5)
    if mode == "overlay":
        output = dict(
            scene_overlays=[
                dict(id="OV_x", scene="SC_a0_n0", order=0, when=cond, narration_seed="钟响")
            ]
        )
    else:
        action = parts[0].content.actions[0].id
        if mode == "hidden":
            cp = next(e.content for e in parts if e.content.choice_candidates)
            action = cp.choice_candidates[0].action
            cond = flag(True, "FL_mid")
        output = dict(label_variants=[dict(action=action, variants=[dict(when=cond, seed="标签")])])
    with pytest.raises(GateError, match=issues.E_TEXT_DEAD_VARIANT):
        generate_overlay(plan, graph, parts, llm_client=FakeLLMClient([output]), run_id="r")


def test_no_nonterminal_writer_detected_only_after_scenes(compiled):
    draft = merge_structural(SPEC, *compiled).content.model_copy(deep=True)
    data = conditional(flag())
    data["text"] = data.pop("text_variants")
    draft.events.append(DraftEvent.model_validate(data))
    with pytest.raises(GateError, match=issues.E_DEAD_EVENT):
        check_sources(draft)
    data["when"] = flag(True, "FL_mid")
    draft.events[-1] = DraftEvent.model_validate(data)
    check_sources(draft)


@pytest.mark.parametrize("op", ["eq", "ne", "lt", "le", "gt", "ge"])
def test_integer_comparisons_match_exhaustive_small_domain(op):
    import operator

    adapter = TypeAdapter(Condition)
    for threshold in range(8):
        c = adapter.validate_python(clock(op, threshold))
        assert possible({"clock": (1, 4)}, c) is any(
            getattr(operator, op)(i, threshold) for i in range(1, 5)
        )


@pytest.mark.parametrize("value", [4, 8])
def test_four_tick_macro_rejects_step_based_clock(value):
    plan = deepcopy(macro())
    act = plan["acts"][0]
    act["time"] = dict(ticks=4, steps_per_tick=3)
    act["ticks"].pop()
    plan["global_events"].pop()
    plan["global_events"][-2]["is_doom_omen"] = True
    plan["global_events"][-1]["effects"] = [end("fail")]
    plan["global_events"].append(conditional(clock("ge", value)))
    with pytest.raises(GateError, match=r"clock=0\.\.3"):
        _generate(plan)


def test_sources_require_direction_and_allow_real_cost_tag(compiled):
    from aimud.contracts.qualities import TieredDef
    from aimud.contracts.scenario import CostTag

    data = deepcopy(macro())
    cost = tier()
    crossing(data, cost, 1, "up")
    draft = merge_structural(SPEC, *compiled).content.model_copy(deep=True)
    draft.qualities.tiered.append(TieredDef.model_validate(cost))
    ev = data["global_events"][-1]
    ev["text"] = ev.pop("text_variants")
    draft.events.append(DraftEvent.model_validate(ev))
    with pytest.raises(GateError, match=issues.E_DEAD_EVENT):
        check_sources(draft)
    block = draft.scenes[0].actions[0].outcomes[0][1]
    block.cost_tags.append(CostTag.model_validate(dict(var="CS_cost", intensity="mid")))
    check_sources(draft)


def test_unwritten_progress_guard_and_entry_default(compiled):
    from aimud.contracts.qualities import ProgressDef

    draft = merge_structural(SPEC, *compiled).content.model_copy(deep=True)
    draft.qualities.progress.append(
        ProgressDef.model_validate(
            dict(id="PG_fixed", act="AT_hall", max=2, initial=1, note="不变")
        )
    )
    data = conditional(dict(op="progress_cmp", var="PG_fixed", cmp="ge", value=2))
    data["text"] = data.pop("text_variants")
    draft.events.append(DraftEvent.model_validate(data))
    with pytest.raises(GateError, match=issues.E_DEAD_EVENT):
        check_sources(draft)
    data["when"]["value"] = 1
    draft.events[-1] = DraftEvent.model_validate(data)
    check_sources(draft)


def test_early_terminal_tick_prevents_later_ticks():
    plan = macro()
    plan["global_events"][0]["effects"] = [end("safe")]
    with pytest.raises(GateError, match=issues.E_DEAD_EVENT):
        _generate(plan)


def test_correct_candidate_cannot_exclusively_deliver_survival(compiled):
    raw, run = _scene(compiled, final=True)
    winner = next(c["action"] for c in raw["choice_candidates"] if c["is_correct"])
    action = next(a for a in raw["actions"] if a["id"] == winner)
    action["outcomes"][0][1]["effects"] = [end("safe")]
    with pytest.raises(GateError, match=issues.E_CP_FINAL_NO_EFFECT):
        run()


def test_multiple_scene_requirements_cannot_coexist():
    adapter = TypeAdapter(Condition)
    a, b = [adapter.validate_python(dict(op="at_scene", scene=k)) for k in ("SC_a", "SC_b")]
    assert possible({}, a, b) is False
    assert possible({}, a, scene="SC_b") is False
    assert possible({}, a, scene="SC_a") is True


@pytest.mark.parametrize(
    ("field", "code"),
    [("visible_when", issues.E_DEAD_ACTION), ("enabled_when", issues.E_GREY_FOREVER)],
)
def test_action_cannot_wait_for_flag_written_only_on_exit(compiled, field, code):
    draft = merge_structural(SPEC, *compiled).content.model_copy(deep=True)
    action = draft.scenes[0].actions[0]
    guard = TypeAdapter(Condition).validate_python(flag())
    draft.scenes[0].actions[0] = action.model_copy(update={field: guard})
    with pytest.raises(GateError, match=code):
        check_sources(draft)


@pytest.mark.parametrize("direction,reverse", [("up", "down"), ("down", "up")])
def test_disposition_return_to_initial_needs_both_directions(compiled, direction, reverse):
    from aimud.contracts.effects import EndScenario
    from aimud.contracts.qualities import TieredDef
    from aimud.contracts.scenario import DispositionTag

    plan = macro()
    disp = tier(initial=1, polarity="negative_up")
    crossing(plan, disp, 1, direction)
    draft = merge_structural(SPEC, *compiled).content.model_copy(deep=True)
    draft.qualities.tiered.append(TieredDef.model_validate(disp))
    ev = plan["global_events"][-1]
    ev["text"] = ev.pop("text_variants")
    draft.events.append(DraftEvent.model_validate(ev))
    blocks = (
        block
        for scene in draft.scenes
        for action in scene.actions
        for _, block in action.outcomes
        if not any(isinstance(e, EndScenario) for e in block.effects)
    )
    for i, sign in enumerate((direction, reverse)):
        block = next(blocks)
        block.disposition_tags.append(
            DispositionTag.model_validate(dict(var="DP_trust", direction=sign, intensity="mid"))
        )
        if i == 0:
            with pytest.raises(GateError, match=issues.E_DEAD_EVENT):
                check_sources(draft)
    check_sources(draft)


def test_tick_text_can_only_see_its_own_cell():
    plan = macro()
    first = plan["global_events"][0]
    first["text_variants"].insert(0, dict(when=clock("ge", 2), seed="下一格"))
    with pytest.raises(GateError, match=issues.E_TEXT_DEAD_VARIANT):
        _generate(plan)


def consume(var="FL_mid", value=True):
    return dict(type="set_flag", var=var, value=value)


@pytest.mark.parametrize("kind", ["conditional", "tick", "tier_cross"])
@pytest.mark.parametrize("value", [False, True])
def test_global_events_never_own_consume_flags(kind, value):
    plan = deepcopy(macro())
    if kind == "conditional":
        plan["global_events"].append(conditional(clock("ge", 1)))
    elif kind == "tier_cross":
        t = tier()
        plan["global_qualities"]["tiered"].append(t)
        crossing(plan, t, 1, "up")
    event = plan["global_events"][0 if kind == "tick" else -1]
    event["effects"].append(consume(value=value))
    with pytest.raises(GateError, match=issues.E_CP_GATED) as error:
        _generate(plan)
    assert error.value.issues[0].refs == ["CP_mid", event["id"], "FL_mid"]


@pytest.mark.parametrize("writer", ["investigate", "local", "ordinary", "foreign", "reset"])
def test_g4_exclusive_consume_writer(compiled, writer):
    raw, run = _scene(compiled, final=writer in {"ordinary", "foreign", "reset"})
    candidates = {c["action"] for c in raw["choice_candidates"]}
    if writer == "local":
        raw["local_events"] = [local_event(clock("ge", 1), [consume()])]
    else:
        action = next(
            a for a in raw["actions"] if (a["id"] in candidates) == (writer in {"foreign", "reset"})
        )
        effects = action["outcomes"][0][1]["effects"]
        if writer == "reset":
            effects[0] = consume("FL_final", False)  # 即使同时结束也不能清空
        else:
            effects.insert(0, consume(value=writer != "investigate"))
    with pytest.raises(GateError, match=issues.E_CP_GATED):
        run()


def test_g4_read_only_condition_and_terminal_candidate_allowed(compiled):
    raw, run = _scene(compiled, final=True)
    for row in raw["choice_candidates"]:
        a = next(a for a in raw["actions"] if a["id"] == row["action"])
        a["enabled_when"] = flag(True, "FL_mid")
        a["outcomes"][0][1]["effects"].pop(0)
    run()


def _gate_draft(compiled, gate):
    from aimud.contracts.pipeline import StructuralScenario

    data = merge_structural(SPEC, *compiled).content.model_dump(mode="json")
    points = data["structure"]["archetype_data"]
    # 推理链跨结论，并通过摘要依赖 KN_mark。
    kn = data["qualities"]["knowledge"]
    kn += [
        dict(kn[0], id="KN_other"),
        dict(kn[0], id="KN_extra"),
        dict(kn[0], id="KN_summary", summary_of=["KN_mark", "KN_other"]),
    ]
    points["conclusions"][0]["support_sets"] = [["KN_summary"]]
    points["conclusions"].append(
        dict(points["conclusions"][0], id="CN_outer", support_sets=[["CN_stamp"]])
    )
    mid = next(cp for cp in points["choice_points"] if cp["stage"] == "mid")
    mid["infer_from"] = ["CN_outer"]
    members = {c["action"] for c in mid["candidates"]}
    for room in data["scenes"]:
        for action in room["actions"]:
            if action["id"] in members:
                action["enabled_when"] = gate
    return StructuralScenario.model_validate(data)


@pytest.mark.parametrize("writer", ["direct", "event", "split", "other_cp"])
def test_proof_gate_uses_all_materials_and_all_outcomes(compiled, writer):
    from aimud.contracts.effects import GrantKnowledge, SetProgress
    from aimud.contracts.pipeline import DraftAction

    guard = dict(op="progress_cmp", var="PG_lamp", cmp="eq", value=1)
    if writer == "direct":
        guard = dict(op="has", k="KN_mark")
    draft = _gate_draft(compiled, guard)
    effects = [
        SetProgress(type="set_progress", var="PG_lamp", value=1),
        GrantKnowledge(type="grant_knowledge", k="KN_mark"),
    ]
    if writer == "event":
        draft.events[0].effects.extend(effects)
    elif writer == "split":
        # 同一动作不同结果分别写入和授证也构成门控。
        action = draft.scenes[0].actions[0].model_dump(mode="json")
        action["check"] = dict(tag="RQ_lore", risk="low", outcomes_allowed=["success", "failure"])
        action["outcomes"].append(["failure", dict(action["outcomes"][0][1], effects=[effects[0]])])
        draft.scenes[0].actions[0] = DraftAction.model_validate(action)
    elif writer == "other_cp":
        cp = next(c for c in draft.structure.archetype_data.choice_points if c.stage == "final")
        a = next(a for s in draft.scenes for a in s.actions if a.id == cp.candidates[0].action)
        a.outcomes[0][1].effects[:0] = effects
    with pytest.raises(GateError, match=issues.E_CP_GATED) as exc:
        check_sources(draft)
    assert exc.value.issues[0].refs[0] == "CP_mid"
    assert "KN_mark" in exc.value.issues[0].refs


def test_proof_gating_excludes_self_and_unrelated_knowledge(compiled):
    from aimud.contracts.effects import GrantKnowledge, SetProgress

    draft = _gate_draft(compiled, dict(op="progress_cmp", var="PG_lamp", cmp="eq", value=1))
    mid = next(c for c in draft.structure.archetype_data.choice_points if c.stage == "mid")
    a = next(a for s in draft.scenes for a in s.actions if a.id == mid.candidates[0].action)
    write = SetProgress(type="set_progress", var="PG_lamp", value=1)
    a.outcomes[0][1].effects[:0] = [write, GrantKnowledge(type="grant_knowledge", k="KN_mark")]
    draft.events[0].effects.extend([write, GrantKnowledge(type="grant_knowledge", k="KN_extra")])
    check_sources(draft)


@pytest.mark.parametrize("guard", [clock("eq", 0), flag(False, "FL_mid"), dict(op="true")])
def test_local_event_must_not_hold_at_start(compiled, guard):
    raw, run = _scene(compiled)
    raw["local_events"] = [local_event(guard)]
    with pytest.raises(GateError, match=issues.E_EVENT_AT_INIT):
        run()
    raw["local_events"] = [local_event(clock("ge", 1))]
    run()


def test_non_start_scene_can_trigger_on_arrival(compiled):
    raw, run = _scene(compiled, final=True)
    ev = local_event(dict(op="true"))
    ev["id"] = "EV_" + raw["scene"][3:] + "__arrived"
    ev["when"]["args"][0]["scene"] = raw["scene"]
    raw["local_events"] = [ev]
    run()


@pytest.mark.parametrize("case", ["or", "other_exit", "non_move", "checked_move"])
def test_doom_does_not_blame_escape_without_matching_evidence(compiled, case):
    from aimud.contracts.pipeline import DraftAction
    from aimud.repair.router import decide_repair

    draft = merge_structural(SPEC, *compiled).content.model_copy(deep=True)
    start = draft.scenes[0]
    escape = start.actions[1]
    assert escape.id.endswith("__escape")
    guard = flag(True, "FL_mid")
    if case == "or":
        guard = dict(op="any", args=[guard, clock("ge", 3)])
    if case == "other_exit":
        start.actions.append(escape.model_copy(update={"id": "AC_a0_n0__other"}))
    start.actions[1] = escape.model_copy(
        update={"visible_when": TypeAdapter(Condition).validate_python(guard)}
    )
    room = draft.scenes[5]
    index = next(i for i, a in enumerate(room.actions) if a.id.endswith("__walk0"))
    if case == "checked_move":
        action = room.actions[index].model_dump(mode="json")
        action["check"] = dict(tag="RQ_lore", risk="low", outcomes_allowed=["success", "failure"])
        action["outcomes"].append(["failure", dict(action["outcomes"][0][1], effects=[])])
        room.actions[index] = DraftAction.model_validate(action)
    source = start.actions[0] if case == "non_move" else room.actions[index]
    problem = GateError(
        issues.E_DOOM_UNCONTROLLED,
        "无征兆",
        source.id,
        "failure" if case == "checked_move" else "success",
    )
    result = decide_repair(
        draft, problem.issues, llm_client=FakeLLMClient([]), run_id="r", retries_in_stage=0
    )
    assert result.target_layer != "G4"


@pytest.mark.parametrize("operation", ["give_item", "take_item"])
def test_item_writer_cannot_gate_evidence(compiled, operation):
    from aimud.contracts.effects import Effect
    from aimud.contracts.qualities import ItemDef

    draft = _gate_draft(compiled, dict(op="item_cmp", var="IT_key", cmp="eq", value=1))
    draft.qualities.items.append(
        ItemDef.model_validate(
            dict(id="IT_key", name="铜匙", act="AT_hall", max=1, initial=0, note="钥匙")
        )
    )
    stamp = draft.scenes[0].actions[0]
    stamp.outcomes[0][1].effects.append(
        TypeAdapter(Effect).validate_python(dict(type=operation, var="IT_key", count=1))
    )
    with pytest.raises(GateError, match=issues.E_CP_GATED) as exc:
        check_sources(draft)
    assert exc.value.issues[0].refs == ["CP_mid", "IT_key", stamp.id, "KN_mark"]


def test_start_event_checks_optional_hook_entry(compiled):
    plan = deepcopy(macro())
    plan["global_qualities"]["items"].append(
        dict(id="IT_key", name="铜匙", act="AT_hall", max=1, initial=0, note="钥匙")
    )
    plan["entry_hooks"] = [
        dict(id="HK_key", requires_tag="TG_key", grants_item="IT_key", consume_on_use=True)
    ]
    graph = compiled[3].content
    contract = graph.contracts[0]
    raw = scene(contract.model_dump(mode="json"))
    raw["local_events"] = [local_event(dict(op="item_cmp", var="IT_key", cmp="eq", value=1))]
    with pytest.raises(GateError, match=issues.E_EVENT_AT_INIT):
        validate_expansion(SceneExpansion.model_validate(raw), contract, _generate(plan), graph)
