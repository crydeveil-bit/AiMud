"""核心 V3 静态检查测试（T-M2 static_checks）。"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path

import pytest
from vstatic_helpers import EXIT as EXIT_EFFECT
from vstatic_helpers import (
    SCALE,
    D,
    action,
    action_of,
    all_,
    any_,
    at,
    base,
    block,
    codes_of,
    display,
    enter,
    event,
    event_of,
    flag_c,
    grant,
    has,
    move,
    neg,
    prog_c,
    run,
    scene_of,
    set_flag,
    set_prog,
    success_block,
    v,
    vw,
)
from vstatic_helpers import end as end_effect

from aimud.contracts import issues as codes
from aimud.contracts.config import ScaleConfig
from aimud.contracts.enums import Severity
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.validator.static import static_checks

ROOT = Path(__file__).resolve().parents[2]


def test_base_is_clean() -> None:
    assert run(base()) == []


def test_f1_micro_fixture_is_clean() -> None:
    directory = ROOT / "fixtures/micro"
    raw = (directory / "migration_v2.json").read_bytes()
    result = migrate_v1_to_v2(
        (directory / "scenario.json").read_bytes(),
        raw,
        raw,
        old_scale=(directory / "scale.json").read_bytes(),
        old_metrics=(directory / "metrics.json").read_bytes(),
        validator_version="test",
        migrated_at="2026-12-13T00:00:00Z",
    )
    assert static_checks(result.scenario, result.scale) == []


def test_issue_shape() -> None:
    d = base()
    d["scenes"][1]["actions"] = []
    (issue,) = run(d)
    assert issue.code == codes.E_NO_ALWAYS_ACTION
    assert issue.severity == Severity.error
    assert issue.layer == "V3"
    assert issue.trace is None
    assert issue.refs == ["SC_b"]


def test_deterministic() -> None:
    d = base()
    d["scenes"][1]["actions"] = []
    d["events"].append(event("EV_t3", kind="tick"))
    assert [i.model_dump() for i in run(d)] == [i.model_dump() for i in run(d)]


# ---------------------------------------------------------------- E_ID_DUP


def test_id_dup_positive() -> None:
    assert codes.E_ID_DUP not in codes_of(base())


def _dup_scene(d: D) -> None:
    d["scenes"].append(copy.deepcopy(scene_of(d, "SC_b")))


def _dup_action_across_scenes(d: D) -> None:
    scene_of(d, "SC_b")["actions"].append(copy.deepcopy(action_of(d, "AC_b__wait")))


def _dup_knowledge(d: D) -> None:
    d["qualities"]["knowledge"].append(copy.deepcopy(d["qualities"]["knowledge"][0]))


def _dup_event(d: D) -> None:
    d["events"].append(copy.deepcopy(event_of(d, "EV_t3")))


def _dup_entity(d: D) -> None:
    d["truth"]["entities"].append(copy.deepcopy(d["truth"]["entities"][0]))


def _dup_ending(d: D) -> None:
    d["endings"].append(copy.deepcopy(d["endings"][0]))


def _dup_overlay(d: D) -> None:
    d["overlays"].append(copy.deepcopy(d["overlays"][0]))


def _dup_act(d: D) -> None:
    d["structure"]["acts"].append(d["structure"]["acts"][0] | {"order": 2})


@pytest.mark.parametrize(
    "mutate",
    [
        _dup_scene,
        _dup_action_across_scenes,
        _dup_knowledge,
        _dup_event,
        _dup_entity,
        _dup_ending,
        _dup_overlay,
        _dup_act,
    ],
)
def test_id_dup_negative(mutate: Callable[[D], None]) -> None:
    d = base()
    mutate(d)
    assert codes.E_ID_DUP in codes_of(d)  # 且不得抛异常


# ---------------------------------------------------------------- E_REF_MISSING


def test_ref_missing_positive() -> None:
    assert codes.E_REF_MISSING not in codes_of(base())


def _r_visible_has(d: D) -> None:
    action_of(d, "AC_a__wait")["visible_when"] = has("KN_zzz")


def _r_enabled_progress(d: D) -> None:
    action_of(d, "AC_a__wait")["enabled_when"] = prog_c("PG_zzz", "ge", 1)


def _r_cond_item(d: D) -> None:
    action_of(d, "AC_a__wait")["enabled_when"] = {
        "op": "item_cmp",
        "var": "IT_zzz",
        "cmp": "ge",
        "value": 1,
    }


def _r_cond_tier(d: D) -> None:
    action_of(d, "AC_a__wait")["enabled_when"] = {
        "op": "tier_cmp",
        "var": "CS_zzz",
        "cmp": "ge",
        "value": 1,
    }


def _r_cond_flag(d: D) -> None:
    action_of(d, "AC_a__wait")["enabled_when"] = flag_c("FL_zzz")


def _r_cond_scene(d: D) -> None:
    action_of(d, "AC_a__wait")["enabled_when"] = at("SC_zzz")


def _r_label_variant(d: D) -> None:
    action_of(d, "AC_a__wait")["label"] = vw(has("KN_zzz"))


def _r_scene_text_variant(d: D) -> None:
    scene_of(d, "SC_b")["text"]["revisit"] = vw(has("KN_zzz"))


def _r_overlay_when(d: D) -> None:
    d["overlays"][0]["when"] = has("KN_zzz")


def _r_ending_variant(d: D) -> None:
    d["endings"][0]["text"] = vw(has("KN_zzz"))


def _r_event_when(d: D) -> None:
    event_of(d, "EV_a__ping")["when"] = all_(at("SC_a"), has("KN_zzz"))


def _r_effect_grant(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["effects"] = [grant("KN_zzz")]


def _r_effect_move(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["effects"] = [move("SC_zzz")]


def _r_effect_enter(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["effects"] = [enter("SC_zzz")]


def _r_effect_end(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["effects"] = [end_effect("ED_zzz")]


def _r_effect_item(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["effects"] = [
        {"type": "give_item", "var": "IT_zzz", "count": 1}
    ]


def _r_effect_progress(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["effects"] = [set_prog("PG_zzz", 1)]


def _r_effect_flag(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["effects"] = [set_flag("FL_zzz")]


def _r_event_effect(d: D) -> None:
    event_of(d, "EV_t3")["effects"] = [grant("KN_zzz")]


def _r_cost_tag(d: D) -> None:
    success_block(action_of(d, "AC_a__wait"))["cost_tags"] = [{"var": "CS_zzz", "intensity": "mid"}]


def _r_clock_event(d: D) -> None:
    d["structure"]["acts"][0]["clock"]["ticks"][0]["events"] = ["EV_zzz"]


def _r_cross_event(d: D) -> None:
    d["qualities"]["tiered"][0]["cross_events"][0]["event"] = "EV_zzz"


def _r_start_scene(d: D) -> None:
    d["structure"]["start_scene"] = "SC_zzz"


def _r_spine(d: D) -> None:
    d["structure"]["progress_spines"] = ["PG_zzz"]


def _r_scene_act(d: D) -> None:
    scene_of(d, "SC_b")["act"] = "AT_zzz"


def _r_overlay_scene(d: D) -> None:
    d["overlays"][0]["scene"] = "SC_zzz"
    d["overlays"][0]["id"] = "OV_plain"


def _r_fact_entity(d: D) -> None:
    d["truth"]["facts"][0]["entity"] = "EN_zzz"


def _r_fact_time(d: D) -> None:
    d["truth"]["facts"][0]["time"] = "TM_zzz"


def _r_before(d: D) -> None:
    d["truth"]["timeline"]["before"] = [["TM_t1", "TM_zzz"]]


def _r_twist(d: D) -> None:
    d["truth"]["twists"][0]["reinterprets"] = ["FC_zzz"]


def _r_fact_refs(d: D) -> None:
    d["qualities"]["knowledge"][0]["fact_refs"] = ["FC_zzz"]


_REF_CASES = [
    _r_visible_has,
    _r_enabled_progress,
    _r_cond_item,
    _r_cond_tier,
    _r_cond_flag,
    _r_cond_scene,
    _r_label_variant,
    _r_scene_text_variant,
    _r_overlay_when,
    _r_ending_variant,
    _r_event_when,
    _r_effect_grant,
    _r_effect_move,
    _r_effect_enter,
    _r_effect_end,
    _r_effect_item,
    _r_effect_progress,
    _r_effect_flag,
    _r_event_effect,
    _r_cost_tag,
    _r_clock_event,
    _r_cross_event,
    _r_start_scene,
    _r_spine,
    _r_scene_act,
    _r_overlay_scene,
    _r_fact_entity,
    _r_fact_time,
    _r_before,
    _r_twist,
    _r_fact_refs,
]


@pytest.mark.parametrize("mutate", _REF_CASES, ids=lambda f: f.__name__)
def test_ref_missing_negative(mutate: Callable[[D], None]) -> None:
    d = base()
    mutate(d)
    assert codes.E_REF_MISSING in codes_of(d)


def test_ref_missing_checks_variable_kind() -> None:
    """变量按种类核对：has 引用一个存在的进度 ID 也算缺失（KN_ 前缀的 ID 不存在于知识表）。"""
    d = base()
    action_of(d, "AC_a__wait")["visible_when"] = has("KN_a__nope")
    assert codes.E_REF_MISSING in codes_of(d)


# ---------------------------------------------------------------- E_LOCAL_SCOPE


def test_local_scope_positive() -> None:
    # 基础剧本在本场景的行为、局部事件、场景文本、叠加段落里使用局部变量
    d = base()
    scene_of(d, "SC_a")["text"]["revisit"] = vw(has("KN_a__loc"))
    d["overlays"].append(
        {
            "id": "OV_plain",
            "scene": "SC_a",
            "when": flag_c("FL_a__seen"),
            "order": 1,
            "text": "全局叠加",
        }
    )
    assert codes.E_LOCAL_SCOPE not in codes_of(d)


def test_local_scope_action_slug_mismatch() -> None:
    d = base()
    scene_of(d, "SC_b")["actions"].append(action("AC_a__stray"))
    assert codes.E_LOCAL_SCOPE in codes_of(d)


def test_local_scope_local_id_scene_missing() -> None:
    for mutate in (
        lambda d: d["qualities"]["knowledge"].append(
            {"id": "KN_nowhere__x", "journal": "未知", "fact_refs": ["FC_a"], "note": "n"}
        ),
        lambda d: d["qualities"]["progress"].append(
            {"id": "PG_nowhere__x", "min": 0, "max": 1, "initial": 0, "note": "n"}
        ),
        lambda d: d["qualities"]["flags"].append(
            {"id": "FL_nowhere__x", "reversible": True, "initial": False, "note": "n"}
        ),
        lambda d: d["events"].append(event("EV_nowhere__x", when=all_(at("SC_a"), has("KN_b")))),
        lambda d: d["overlays"].append(
            {"id": "OV_nowhere__x", "scene": "SC_a", "when": TRUE_COND, "order": 1, "text": "t"}
        ),
    ):
        d = base()
        mutate(d)
        assert codes.E_LOCAL_SCOPE in codes_of(d)


TRUE_COND: D = {"op": "true"}


def test_local_scope_overlay_scene_mismatch() -> None:
    d = base()
    d["overlays"][0]["scene"] = "SC_b"  # OV_a__o 属于 SC_a
    assert codes.E_LOCAL_SCOPE in codes_of(d)


def _s_other_scene_action_cond(d: D) -> None:
    action_of(d, "AC_b__wait")["visible_when"] = has("KN_a__loc")


def _s_other_scene_action_effect(d: D) -> None:
    success_block(action_of(d, "AC_b__wait"))["effects"] = [set_flag("FL_a__seen")]


def _s_other_scene_action_text(d: D) -> None:
    success_block(action_of(d, "AC_b__wait"))["text"] = vw(has("KN_a__loc"))


def _s_other_scene_action_label(d: D) -> None:
    action_of(d, "AC_b__wait")["label"] = vw(has("KN_a__loc"))


def _s_other_scene_text(d: D) -> None:
    scene_of(d, "SC_b")["text"]["first_visit"] = vw(has("KN_a__loc"))


def _s_global_event_when(d: D) -> None:
    event_of(d, "EV_t3")["effects"] = [grant("KN_a__loc")]


def _s_global_event_cond(d: D) -> None:
    d["events"].append(event("EV_glob", when=has("KN_a__loc")))


def _s_global_event_text(d: D) -> None:
    event_of(d, "EV_cross")["text"] = vw(has("KN_a__loc"))


def _s_ending_text(d: D) -> None:
    d["endings"][0]["text"] = vw(has("KN_a__loc"))


def _s_other_overlay(d: D) -> None:
    d["overlays"].append(
        {"id": "OV_b__o", "scene": "SC_b", "when": has("KN_a__loc"), "order": 0, "text": "t"}
    )


def _s_other_local_event(d: D) -> None:
    d["events"].append(event("EV_b__x", when=all_(at("SC_b"), has("KN_a__loc")), text=v("x")))


def _s_spine_local(d: D) -> None:
    d["qualities"]["progress"].append(
        {"id": "PG_a__p", "min": 0, "max": 1, "initial": 0, "note": "n"}
    )
    d["structure"]["progress_spines"] = ["PG_a__p"]


@pytest.mark.parametrize(
    "mutate",
    [
        _s_other_scene_action_cond,
        _s_other_scene_action_effect,
        _s_other_scene_action_text,
        _s_other_scene_action_label,
        _s_other_scene_text,
        _s_global_event_when,
        _s_global_event_cond,
        _s_global_event_text,
        _s_ending_text,
        _s_other_overlay,
        _s_other_local_event,
        _s_spine_local,
    ],
    ids=lambda f: f.__name__,
)
def test_local_scope_negative(mutate: Callable[[D], None]) -> None:
    d = base()
    mutate(d)
    assert codes.E_LOCAL_SCOPE in codes_of(d)


# ---------------------------------------------------------------- E_LOCAL_EVENT_SCOPE


def test_local_event_scope_positive() -> None:
    assert codes.E_LOCAL_EVENT_SCOPE not in codes_of(base())


def test_local_event_scope_not_conditional() -> None:
    d = base()
    d["events"].append(event("EV_a__tk", kind="tick"))
    assert codes.E_LOCAL_EVENT_SCOPE in codes_of(d)


def test_local_event_scope_when_not_all() -> None:
    d = base()
    event_of(d, "EV_a__ping")["when"] = at("SC_a")
    assert codes.E_LOCAL_EVENT_SCOPE in codes_of(d)


def test_local_event_scope_missing_at_scene() -> None:
    d = base()
    event_of(d, "EV_a__ping")["when"] = all_(has("KN_b"), flag_c("FL_rev"))
    assert codes.E_LOCAL_EVENT_SCOPE in codes_of(d)


def test_local_event_scope_wrong_scene() -> None:
    d = base()
    event_of(d, "EV_a__ping")["when"] = all_(at("SC_b"), has("KN_b"))
    assert codes.E_LOCAL_EVENT_SCOPE in codes_of(d)


def test_local_event_scope_at_scene_not_direct_child() -> None:
    d = base()
    event_of(d, "EV_a__ping")["when"] = all_(any_(at("SC_a"), has("KN_b")), has("KN_b"))
    assert codes.E_LOCAL_EVENT_SCOPE in codes_of(d)


# ---------------------------------------------------------------- E_TIMELINE_CYCLE


def test_timeline_cycle_positive() -> None:
    d = base()
    d["truth"]["timeline"]["points"].extend(
        [{"id": "TM_t3", "label": "c"}, {"id": "TM_t4", "label": "d"}]
    )
    # 菱形 DAG
    d["truth"]["timeline"]["before"] = [
        ["TM_t1", "TM_t2"],
        ["TM_t1", "TM_t3"],
        ["TM_t2", "TM_t4"],
        ["TM_t3", "TM_t4"],
    ]
    assert codes.E_TIMELINE_CYCLE not in codes_of(d)


def test_timeline_cycle_two_nodes() -> None:
    d = base()
    d["truth"]["timeline"]["before"] = [["TM_t1", "TM_t2"], ["TM_t2", "TM_t1"]]
    issues = [i for i in run(d) if i.code == codes.E_TIMELINE_CYCLE]
    assert len(issues) == 1
    assert issues[0].refs == ["TM_t1", "TM_t2"]


def test_timeline_cycle_self_loop() -> None:
    d = base()
    d["truth"]["timeline"]["before"] = [["TM_t1", "TM_t1"]]
    assert codes.E_TIMELINE_CYCLE in codes_of(d)


def test_timeline_cycle_downstream_not_blamed() -> None:
    d = base()
    d["truth"]["timeline"]["points"].append({"id": "TM_t3", "label": "c"})
    d["truth"]["timeline"]["before"] = [["TM_t1", "TM_t2"], ["TM_t2", "TM_t1"], ["TM_t2", "TM_t3"]]
    (issue,) = [i for i in run(d) if i.code == codes.E_TIMELINE_CYCLE]
    assert issue.refs == ["TM_t1", "TM_t2"]


# ---------------------------------------------------------------- E_FACT_CONFLICT


def _fact(fid: str, value: str, time: str | None = "TM_t1", attr: str = "state") -> D:
    return {
        "id": fid,
        "entity": "EN_a",
        "attr": attr,
        "value": value,
        "time": time,
        "statement": "s",
        "spoiler_terms": [],
    }


def test_fact_conflict_positive() -> None:
    d = base()
    d["truth"]["facts"].append(_fact("FC_b", "活着", time="TM_t2"))  # 不同时间
    d["truth"]["facts"].append(_fact("FC_c", "活着", attr="mood"))  # 不同 attr
    d["truth"]["facts"].append(_fact("FC_d", "已死"))  # 同 key 同 value：不冲突
    assert codes.E_FACT_CONFLICT not in codes_of(d)


def test_fact_conflict_negative() -> None:
    d = base()
    d["truth"]["facts"].append(_fact("FC_b", "活着"))
    (issue,) = [i for i in run(d) if i.code == codes.E_FACT_CONFLICT]
    assert issue.refs == ["FC_a", "FC_b"]


def test_fact_conflict_time_none() -> None:
    d = base()
    d["truth"]["facts"][0]["time"] = None
    d["truth"]["facts"].append(_fact("FC_b", "活着", time=None))
    assert codes.E_FACT_CONFLICT in codes_of(d)


# ---------------------------------------------------------------- E_TIER_EVENT_REF


def test_tier_event_ref_positive() -> None:
    assert codes.E_TIER_EVENT_REF not in codes_of(base())


def test_tier_event_ref_unreferenced() -> None:
    d = base()
    d["events"].append(event("EV_cross2", kind="tier_cross"))
    assert codes.E_TIER_EVENT_REF in codes_of(d)


def test_tier_event_ref_referenced_twice() -> None:
    d = base()
    d["qualities"]["tiered"].append(
        {
            "id": "DP_x",
            "kind": "disposition",
            "disp_class": "DC_folk",
            "polarity": "positive_up",
            "tiers": [{"index": i, "name": f"档{i}"} for i in range(3)],
            "initial": 0,
            "cross_events": [{"tier": 1, "direction": "up", "event": "EV_cross"}],
            "note": "n",
        }
    )
    assert codes.E_TIER_EVENT_REF in codes_of(d)


def test_tier_event_ref_wrong_kind() -> None:
    d = base()
    d["qualities"]["tiered"][0]["cross_events"].append(
        {"tier": 2, "direction": "up", "event": "EV_t3"}
    )
    assert codes.E_TIER_EVENT_REF in codes_of(d)


# ---------------------------------------------------------------- E_CLOCK_KEYS


def test_clock_keys_positive() -> None:
    assert codes.E_CLOCK_KEYS not in codes_of(base())


def test_clock_keys_missing_tick() -> None:
    d = base()
    d["structure"]["acts"][0]["clock"]["ticks"].pop(1)
    assert codes.E_CLOCK_KEYS in codes_of(d)


def test_clock_keys_extra_tick() -> None:
    d = base()
    d["structure"]["acts"][0]["clock"]["ticks"].append({"tick": 5, "events": []})
    assert codes.E_CLOCK_KEYS in codes_of(d)


def test_clock_keys_not_ascending() -> None:
    d = base()
    (
        d["structure"]["acts"][0]["clock"]["ticks"][0],
        d["structure"]["acts"][0]["clock"]["ticks"][1],
    ) = (
        d["structure"]["acts"][0]["clock"]["ticks"][1],
        d["structure"]["acts"][0]["clock"]["ticks"][0],
    )
    assert codes.E_CLOCK_KEYS in codes_of(d)


def test_clock_keys_tick_event_unplaced() -> None:
    d = base()
    d["events"].append(event("EV_t_extra", kind="tick"))
    assert codes.E_CLOCK_KEYS in codes_of(d)


def test_clock_keys_tick_event_twice() -> None:
    d = base()
    d["structure"]["acts"][0]["clock"]["ticks"][0]["events"] = ["EV_t3"]
    assert codes.E_CLOCK_KEYS in codes_of(d)


def test_clock_keys_non_tick_event_in_cell() -> None:
    d = base()
    d["structure"]["acts"][0]["clock"]["ticks"][0]["events"] = ["EV_cross"]
    assert codes.E_CLOCK_KEYS in codes_of(d)


# ---------------------------------------------------------------- E_CLOCK_END_UNBOUND


def test_clock_end_unbound_positive() -> None:
    assert codes.E_CLOCK_END_UNBOUND not in codes_of(base())


def test_clock_end_unbound_no_end() -> None:
    d = base()
    event_of(d, "EV_t4")["effects"] = []
    assert codes.E_CLOCK_END_UNBOUND in codes_of(d)


def test_clock_end_unbound_wrong_ending_type() -> None:
    d = base()
    event_of(d, "EV_t4")["effects"] = [end_effect("ED_safe")]
    assert codes.E_CLOCK_END_UNBOUND in codes_of(d)


def test_clock_end_unbound_end_in_other_cell() -> None:
    d = base()
    event_of(d, "EV_t4")["effects"] = []
    event_of(d, "EV_t3")["effects"] = [end_effect("ED_fail")]
    assert codes.E_CLOCK_END_UNBOUND in codes_of(d)


def test_clock_end_unbound_second_event_in_last_cell_ok() -> None:
    d = base()
    event_of(d, "EV_t4")["effects"] = []
    d["events"].append(event("EV_t4b", kind="tick", effects=[end_effect("ED_fail")]))
    d["structure"]["acts"][0]["clock"]["ticks"][3]["events"] = ["EV_t4", "EV_t4b"]
    assert codes.E_CLOCK_END_UNBOUND not in codes_of(d)


# ---------------------------------------------------------------- E_TIMEOUT_OMEN_MISSING


def test_timeout_omen_positive() -> None:
    assert codes.E_TIMEOUT_OMEN_MISSING not in codes_of(base())


def test_timeout_omen_last_missing() -> None:
    d = base()
    event_of(d, "EV_t4")["is_doom_omen"] = False
    assert codes.E_TIMEOUT_OMEN_MISSING in codes_of(d)


def test_timeout_omen_penultimate_missing() -> None:
    d = base()
    event_of(d, "EV_t3")["is_doom_omen"] = False
    assert codes.E_TIMEOUT_OMEN_MISSING in codes_of(d)


def test_timeout_omen_each_cell_reported_separately() -> None:
    d = base()
    event_of(d, "EV_t3")["is_doom_omen"] = False
    event_of(d, "EV_t4")["is_doom_omen"] = False
    assert codes_of(d).count(codes.E_TIMEOUT_OMEN_MISSING) == 2


def _one_tick(d: D, omen: bool) -> D:
    d["structure"]["acts"][0]["time"]["ticks"] = 1
    d["events"] = [e for e in d["events"] if e["id"] != "EV_t3"]
    d["structure"]["acts"][0]["clock"]["ticks"] = [{"tick": 1, "events": ["EV_t4"]}]
    event_of(d, "EV_t4")["is_doom_omen"] = omen
    return d


def test_timeout_omen_single_tick_positive() -> None:
    assert codes.E_TIMEOUT_OMEN_MISSING not in codes_of(_one_tick(base(), True))


def test_timeout_omen_single_tick_negative() -> None:
    assert codes.E_TIMEOUT_OMEN_MISSING in codes_of(_one_tick(base(), False))


# ---------------------------------------------------------------- E_NO_ALWAYS_ACTION


def test_no_always_action_positive() -> None:
    assert codes.E_NO_ALWAYS_ACTION not in codes_of(base())


def _only(d: D, a: D) -> None:
    scene_of(d, "SC_b")["actions"] = [a]


@pytest.mark.parametrize(
    "make",
    [
        lambda: action("AC_b__x", once=True),
        lambda: action("AC_b__x", visible=has("KN_a")),
        lambda: action("AC_b__x", enabled=has("KN_a")),
        lambda: action("AC_b__x", effects=[enter("SC_i")]),
        lambda: display("AC_b__x"),
    ],
    ids=["once", "visible_when", "enabled_when", "enter_interrupt", "display_time0"],
)
def test_no_always_action_negative(make: Callable[[], D]) -> None:
    d = base()
    _only(d, make())
    assert codes.E_NO_ALWAYS_ACTION in codes_of(d)


def test_no_always_action_empty_scene() -> None:
    d = base()
    scene_of(d, "SC_b")["actions"] = []
    assert codes.E_NO_ALWAYS_ACTION in codes_of(d)


def test_no_always_action_not_checked_for_interrupt_scene() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"] = [action("AC_i__x", once=True, effects=[EXIT_EFFECT])]
    assert codes.E_NO_ALWAYS_ACTION not in codes_of(d)


# ---------------------------------------------------------------- 打断场景


def test_interrupt_positive() -> None:
    cs = codes_of(base())
    for c in (codes.E_INTERRUPT_NO_EXIT, codes.E_INTERRUPT_EXIT, codes.E_NESTED_INTERRUPT):
        assert c not in cs


def test_interrupt_no_exit_no_always_action() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"] = [action("AC_i__x", once=True, effects=[EXIT_EFFECT])]
    assert codes.E_INTERRUPT_NO_EXIT in codes_of(d)


def test_interrupt_no_exit_always_action_leaves_via_move() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"] = [action("AC_i__x", effects=[move("SC_a")])]
    cs = codes_of(d)
    assert codes.E_INTERRUPT_NO_EXIT in cs
    assert codes.E_INTERRUPT_EXIT not in cs  # move_to 结尾本身合法


def test_interrupt_no_exit_empty_scene() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"] = []
    assert codes.E_INTERRUPT_NO_EXIT in codes_of(d)


def test_interrupt_exit_extra_action_with_move_or_end_ok() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"].append(action("AC_i__run", effects=[move("SC_b")]))
    scene_of(d, "SC_i")["actions"].append(action("AC_i__die", effects=[end_effect("ED_fail")]))
    assert codes.E_INTERRUPT_EXIT not in codes_of(d)


def test_interrupt_exit_bad_last_effect() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"].append(
        action("AC_i__x", effects=[EXIT_EFFECT, set_flag("FL_rev")])
    )
    assert codes.E_INTERRUPT_EXIT in codes_of(d)


def test_interrupt_exit_empty_effects() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"].append(action("AC_i__x"))
    assert codes.E_INTERRUPT_EXIT in codes_of(d)


def test_interrupt_exit_display_action_also_violates() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"].append(display("AC_i__look"))
    assert codes.E_INTERRUPT_EXIT in codes_of(d)


def test_interrupt_exit_second_outcome() -> None:
    d = base()
    a = action("AC_i__x", effects=[EXIT_EFFECT])
    a["check"] = {
        "tag": "RQ_perception",
        "risk": "mid",
        "outcomes_allowed": ["success", "failure"],
    }
    a["outcomes"].append(["failure", block([set_flag("FL_rev")])])
    scene_of(d, "SC_i")["actions"].append(a)
    assert codes.E_INTERRUPT_EXIT in codes_of(d)


def test_nested_interrupt() -> None:
    d = base()
    scene_of(d, "SC_i")["actions"].append(
        action("AC_i__nest", effects=[enter("SC_i"), EXIT_EFFECT])
    )
    assert codes.E_NESTED_INTERRUPT in codes_of(d)


def test_enter_interrupt_in_normal_scene_is_not_nested() -> None:
    assert codes.E_NESTED_INTERRUPT not in codes_of(base())  # AC_a__ask


# ---------------------------------------------------------------- E_POLARITY


def test_polarity_positive_double_negation_and_display() -> None:
    d = base()
    action_of(d, "AC_a__wait")["visible_when"] = neg(neg(has("KN_a")))
    assert codes.E_POLARITY not in codes_of(d)
    # 基础剧本里纯展示行为 visible_when 为负极性，合法
    assert codes.E_POLARITY not in codes_of(base())


def test_polarity_negative_allowed_in_text_and_overlay() -> None:
    d = base()
    action_of(d, "AC_a__wait")["label"] = vw(neg(has("KN_a")))
    scene_of(d, "SC_b")["text"]["first_visit"] = vw(neg(has("KN_a")))
    success_block(action_of(d, "AC_b__wait"))["text"] = vw(neg(has("KN_a")))
    event_of(d, "EV_t3")["text"] = vw(neg(has("KN_a")))
    d["endings"][0]["text"] = vw(neg(has("KN_a")))
    d["overlays"].append(
        {"id": "OV_plain", "scene": "SC_b", "when": neg(has("KN_a")), "order": 0, "text": "t"}
    )
    assert codes.E_POLARITY not in codes_of(d)


def test_polarity_visible_when_non_display() -> None:
    d = base()
    action_of(d, "AC_a__wait")["visible_when"] = neg(has("KN_a"))
    assert codes.E_POLARITY in codes_of(d)


def test_polarity_enabled_when_even_for_display_like() -> None:
    d = base()
    action_of(d, "AC_a__wait")["enabled_when"] = all_(flag_c("FL_rev"), neg(has("KN_a")))
    assert codes.E_POLARITY in codes_of(d)


def test_polarity_display_enabled_when_is_strict() -> None:
    d = base()
    action_of(d, "AC_a__look")["enabled_when"] = neg(has("KN_a"))
    assert codes.E_POLARITY in codes_of(d)


def test_polarity_event_when() -> None:
    d = base()
    d["events"].append(event("EV_neg", when=all_(flag_c("FL_rev"), neg(has("KN_a")))))
    assert codes.E_POLARITY in codes_of(d)


def test_polarity_triple_negation_is_negative() -> None:
    d = base()
    action_of(d, "AC_a__wait")["visible_when"] = neg(neg(neg(has("KN_a"))))
    assert codes.E_POLARITY in codes_of(d)


# ---------------------------------------------------------------- E_EVENT_AT_INIT


def test_event_at_init_positive() -> None:
    assert codes.E_EVENT_AT_INIT not in codes_of(base())


def test_event_at_init_negative() -> None:
    d = base()
    d["events"].append(event("EV_now", when=flag_c("FL_rev", False)))
    assert codes.E_EVENT_AT_INIT in codes_of(d)


def test_event_at_init_true_condition() -> None:
    d = base()
    d["events"].append(event("EV_now", when={"op": "true"}))
    (issue,) = [i for i in run(d) if i.code == codes.E_EVENT_AT_INIT]
    assert issue.refs == ["EV_now"]


def test_event_at_init_scene_condition() -> None:
    d = base()
    d["events"].append(event("EV_now", when=at("SC_a")))
    assert codes.E_EVENT_AT_INIT in codes_of(d)
    d = base()
    d["events"].append(event("EV_later", when=at("SC_b")))
    assert codes.E_EVENT_AT_INIT not in codes_of(d)


def test_event_at_init_skipped_on_ref_missing_or_dup() -> None:
    d = base()
    d["events"].append(event("EV_now", when={"op": "true"}))
    d["events"].append(event("EV_bad", when=all_(flag_c("FL_rev"), has("KN_zzz"))))
    cs = codes_of(d)
    assert codes.E_REF_MISSING in cs
    assert codes.E_EVENT_AT_INIT not in cs
    d = base()
    d["events"].append(event("EV_now", when={"op": "true"}))
    d["scenes"].append(copy.deepcopy(scene_of(d, "SC_b")))
    cs = codes_of(d)
    assert codes.E_ID_DUP in cs
    assert codes.E_EVENT_AT_INIT not in cs


# ---------------------------------------------------------------- E_STRUCTURE


def test_structure_positive() -> None:
    assert codes.E_STRUCTURE not in codes_of(base())


def test_structure_start_scene_interrupt() -> None:
    d = base()
    d["structure"]["start_scene"] = "SC_i"
    assert codes.E_STRUCTURE in codes_of(d)


def test_structure_start_scene_not_min_act() -> None:
    d = base()
    d["structure"]["start_scene"] = "SC_b"
    assert codes.E_STRUCTURE in codes_of(d)


def test_structure_act_order_gap() -> None:
    d = base()
    d["structure"]["acts"][1]["order"] = 2
    assert codes.E_STRUCTURE in codes_of(d)


def test_structure_act_order_duplicate() -> None:
    d = base()
    d["structure"]["acts"][1]["order"] = 0
    assert codes.E_STRUCTURE in codes_of(d)


def test_structure_act_order_not_from_zero() -> None:
    d = base()
    d["structure"]["acts"][0]["order"] = 1
    d["structure"]["acts"][1]["order"] = 2
    assert codes.E_STRUCTURE in codes_of(d)


@pytest.mark.parametrize("missing", ["true_end", "fail", "survive"])
def test_structure_missing_ending_type(missing: str) -> None:
    d = base()
    # 把该类型换成 hidden（保持结局 ID 不变，避免引用缺失）
    for e in d["endings"]:
        if e["type"] == missing:
            e["type"] = "hidden"
    issues = [i for i in run(d) if i.code == codes.E_STRUCTURE]
    assert len(issues) == 1
    assert missing in issues[0].message


# ---------------------------------------------------------------- E_DIM_LIMIT


def _scale(**over: object) -> ScaleConfig:
    return SCALE.model_copy(update=over)


def _n_actions(d: D) -> int:
    return sum(len(s["actions"]) for s in d["scenes"])


def test_dim_limit_positive_at_boundaries() -> None:
    d = base()
    n_act = _n_actions(d)
    scale = _scale(
        scenes=(3, 3),
        actions=(n_act, n_act),
        ticks_per_act=(4, 4),
        max_steps_per_act=8,
        max_tiered_vars=1,
        max_irreversible_flags=1,
        max_effectful_once=1,
        max_knowledge=3,
    )
    assert codes.E_DIM_LIMIT not in codes_of(d, scale)


def test_dim_limit_scenes_low_and_high() -> None:
    d = base()
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(scenes=(4, 10)))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(scenes=(1, 2)))


def test_dim_limit_actions_low_and_high() -> None:
    d = base()
    n = _n_actions(d)
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(actions=(n + 1, n + 10)))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(actions=(1, n - 1)))


def test_dim_limit_actions_include_display_and_interrupt() -> None:
    d = base()
    n = _n_actions(d)  # 含纯展示行为与打断场景中的行为
    assert n == 7
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(actions=(n, n)))


def test_dim_limit_ticks_low_and_high() -> None:
    d = base()
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(ticks_per_act=(5, 6)))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(ticks_per_act=(1, 3)))


def test_dim_limit_total_steps() -> None:
    d = base()
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(max_steps_per_act=7))
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(max_steps_per_act=8))


def test_dim_limit_tiered_vars() -> None:
    d = base()
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(max_tiered_vars=0))


def test_dim_limit_irreversible_flags_only_counts_irreversible() -> None:
    d = base()  # 3 个 flag，其中 1 个不可逆
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(max_irreversible_flags=1))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(max_irreversible_flags=0))


def test_dim_limit_reversible_flags_only_counts_reversible() -> None:
    d = base()  # 3 个 flag，其中 2 个可逆
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(max_reversible_flags=2))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(max_reversible_flags=1))


def test_dim_limit_reversible_flags_issue_refs() -> None:
    d = base()
    issues = [i for i in run(d, _scale(max_reversible_flags=0)) if i.code == codes.E_DIM_LIMIT]
    assert [i.refs for i in issues] == [["reversible_flags", "AT_one"]]


def test_dim_limit_effectful_once() -> None:
    d = base()  # AC_a__go 是有效果的 once 行为
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(max_effectful_once=1))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(max_effectful_once=0))


def test_dim_limit_effectful_once_ignores_empty_and_repeatable() -> None:
    d = base()
    scene_of(d, "SC_b")["actions"].append(action("AC_b__noop", once=True))  # 无效果的 once
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(max_effectful_once=1))


def test_dim_limit_effectful_once_counts_tags_only() -> None:
    d = base()
    scene_of(d, "SC_b")["actions"].append(action("AC_b__tag", once=True, cost=["CS_a"]))
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(max_effectful_once=1))
    scene_of(d, "SC_a")["actions"].append(action("AC_a__tag", once=True, cost=["CS_a"]))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(max_effectful_once=1))


def test_dim_limit_knowledge_includes_local() -> None:
    d = base()  # 3 个知识，其中 1 个局部
    assert codes.E_DIM_LIMIT not in codes_of(d, _scale(max_knowledge=3))
    assert codes.E_DIM_LIMIT in codes_of(d, _scale(max_knowledge=2))


def test_dim_limit_one_issue_per_violation() -> None:
    d = base()
    cs = codes_of(d, _scale(scenes=(10, 20), max_tiered_vars=0, max_knowledge=0))
    assert cs.count(codes.E_DIM_LIMIT) == 3


# ---------------------------------------------------------------- 坏输入不抛异常


def test_bad_input_does_not_raise() -> None:
    d = base()
    d["scenes"].append(copy.deepcopy(scene_of(d, "SC_a")))  # ID 重复
    d["events"].append(event("EV_x", when=all_(at("SC_zzz"), has("KN_zzz"))))
    d["structure"]["start_scene"] = "SC_zzz"
    d["structure"]["acts"][0]["clock"]["ticks"][0]["events"] = ["EV_zzz"]
    d["qualities"]["tiered"][0]["cross_events"][0]["event"] = "EV_zzz"
    d["overlays"][0]["scene"] = "SC_zzz"
    d["truth"]["timeline"]["before"] = [["TM_x", "TM_x"]]
    cs = codes_of(d)
    assert codes.E_ID_DUP in cs
    assert codes.E_REF_MISSING in cs


def test_empty_scenario_parts_do_not_raise() -> None:
    d = base()
    d["scenes"] = []
    d["events"] = []
    d["structure"]["acts"][0]["clock"]["ticks"] = []
    d["overlays"] = []
    d["endings"] = []
    d["qualities"]["tiered"] = []
    cs = codes_of(d)
    assert codes.E_REF_MISSING in cs
    assert codes.E_CLOCK_KEYS in cs
    assert codes.E_CLOCK_END_UNBOUND in cs
    assert codes.E_STRUCTURE in cs
