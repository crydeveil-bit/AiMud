"""调查插件测试（T-M2 子任务 B）：static_checks / graph_checks / informed_choice。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest
from vplugin_helpers import (
    F1_SCALE,
    D,
    action,
    all_cond,
    analysis,
    build,
    codes,
    conclusion,
    cp,
    edge,
    effects_of,
    event,
    flag_cond,
    flag_def,
    has_cond,
    menu_of,
    of,
    scale,
    state_at,
    usage,
)

from aimud.contracts.analysis import Analysis, PathUsage
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.config import ACTS_TEST_SCALE, ScaleConfig
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Archetype, Outcome, Severity
from aimud.contracts.issues import (
    E_CONCLUSION_CYCLE,
    E_CP_CANDIDATES,
    E_CP_CONSUME,
    E_CP_COUNT,
    E_CP_CROSS_ACT,
    E_CP_FINAL_BYPASS,
    E_CP_FINAL_NO_EFFECT,
    E_CP_GATED,
    E_CP_MID_NO_EFFECT,
    E_CP_SHARED,
    E_CP_UNIFORM,
    E_CP_UNINFERABLE,
    E_FAULT_REACHABLE,
    E_REDUNDANCY,
    E_REDUNDANCY_FINAL,
    E_REF_MISSING,
    Issue,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index, logical_key
from aimud.validator.plugins.investigation import InvestigationPlugin

# ================================================================ static_checks


def static(mutate: Callable[[D], None] | None = None, **scale_over: object) -> list[Issue]:
    return InvestigationPlugin(scale(**scale_over)).static_checks(build(mutate))


def run(mutate: Callable[[D], None] | None = None, **scale_over: object) -> list[str]:
    return codes(static(mutate, **scale_over))


def test_protocol_and_archetype() -> None:
    plugin: ArchetypePlugin = InvestigationPlugin(F1_SCALE)
    assert plugin.archetype == Archetype.investigation


def test_f1_clean() -> None:
    assert InvestigationPlugin(F1_SCALE).static_checks(build()) == []


def test_issue_shape() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["scene"] = "SC_nope"

    issues = static(m)
    assert issues
    assert all(i.severity == Severity.error and i.layer == "V3" for i in issues)


# ---- E_REF_MISSING


def _ref_cases() -> dict[str, Callable[[D], None]]:
    return {
        "fact": lambda d: conclusion(d, "CN_station_debt")["fact_refs"].append("FC_nope"),
        "support_kn": lambda d: conclusion(d, "CN_station_debt")["support_sets"].append(
            ["KN_nope"]
        ),
        "support_cn": lambda d: conclusion(d, "CN_station_debt")["support_sets"].append(
            ["CN_nope"]
        ),
        "cp_scene": lambda d: cp(d, "CP_well").__setitem__("scene", "SC_nope"),
        "infer_from": lambda d: cp(d, "CP_well")["infer_from"].append("CN_nope"),
        "candidate": lambda d: cp(d, "CP_well")["candidates"][0].__setitem__(
            "action", "AC_well__nope"
        ),
        "consume_flag": lambda d: cp(d, "CP_well").__setitem__("consume_flag", "FL_nope"),
    }


@pytest.mark.parametrize("name", list(_ref_cases()))
def test_ref_missing(name: str) -> None:
    assert E_REF_MISSING in run(_ref_cases()[name])


def test_ref_missing_collects_all_without_raising() -> None:
    def m(d: D) -> None:
        for f in _ref_cases().values():
            f(d)

    assert len(of(static(m), E_REF_MISSING)) >= 7


# ---- E_CONCLUSION_CYCLE


def test_conclusion_cycle_two_nodes() -> None:
    def m(d: D) -> None:
        conclusion(d, "CN_station_debt")["support_sets"].append(["CN_well_name"])

    issues = of(static(m), E_CONCLUSION_CYCLE)
    assert len(issues) == 1
    assert issues[0].refs == ["CN_station_debt", "CN_well_name"]


def test_conclusion_self_loop() -> None:
    def m(d: D) -> None:
        conclusion(d, "CN_well_name")["support_sets"].append(["CN_well_name"])

    assert E_CONCLUSION_CYCLE in run(m)


def test_conclusion_dag_is_not_cycle() -> None:
    # F1 中 CN_well_name 依赖 CN_station_debt：单向依赖不是环
    assert E_CONCLUSION_CYCLE not in run()


# ---- E_CP_CANDIDATES


def test_cp_candidates_too_few() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["candidates"].pop()

    assert E_CP_CANDIDATES in run(m)


def test_cp_candidates_two_correct() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["candidates"][1]["is_correct"] = True

    assert E_CP_CANDIDATES in run(m)


def test_cp_candidates_none_correct() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["candidates"][0]["is_correct"] = False

    assert E_CP_CANDIDATES in run(m)


def test_cp_candidates_duplicate_action() -> None:
    def m(d: D) -> None:
        c = cp(d, "CP_well")["candidates"]
        c[2]["action"] = c[1]["action"]

    assert E_CP_CANDIDATES in run(m)


# ---- E_CP_UNIFORM


def test_cp_uniform_not_in_scene() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["scene"] = "SC_archive"

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_time_cost_differs() -> None:
    def m(d: D) -> None:
        action(d, "AC_well__call_self")["time_cost"] = 2

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_repeat_differs() -> None:
    def m(d: D) -> None:
        action(d, "AC_well__call_self")["repeat"] = "repeatable"

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_enabled_when_differs() -> None:
    def m(d: D) -> None:
        action(d, "AC_well__call_self")["enabled_when"] = {"op": "true"}

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_check_differs() -> None:
    def m(d: D) -> None:
        action(d, "AC_well__call_self")["check"] = {
            "tag": "RQ_will",
            "risk": "mid",
            "outcomes_allowed": ["success"],
        }

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_visible_when_differs() -> None:
    def m(d: D) -> None:
        action(d, "AC_well__call_self")["visible_when"] = all_cond(
            flag_cond("FL_well_answered", False), flag_cond("FL_lamp_lit", False)
        )

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_visible_when_not_all() -> None:
    def m(d: D) -> None:
        for c in cp(d, "CP_well")["candidates"]:
            action(d, c["action"])["visible_when"] = flag_cond("FL_well_answered", False)

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_visible_when_all_without_consume_flag() -> None:
    def m(d: D) -> None:
        for c in cp(d, "CP_well")["candidates"]:
            action(d, c["action"])["visible_when"] = all_cond(flag_cond("FL_lamp_lit", False))

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_consume_flag_value_must_be_false() -> None:
    def m(d: D) -> None:
        for c in cp(d, "CP_well")["candidates"]:
            action(d, c["action"])["visible_when"] = all_cond(flag_cond("FL_well_answered", True))

    assert E_CP_UNIFORM in run(m)


def test_cp_uniform_extra_conjunct_allowed() -> None:
    def m(d: D) -> None:
        for c in cp(d, "CP_well")["candidates"]:
            action(d, c["action"])["visible_when"] = all_cond(
                flag_cond("FL_well_answered", False), flag_cond("FL_lamp_lit", False)
            )

    assert E_CP_UNIFORM not in run(m)


# ---- E_CP_CONSUME


def test_cp_consume_reversible_flag() -> None:
    def m(d: D) -> None:
        flag_def(d, "FL_well_answered")["reversible"] = True

    assert E_CP_CONSUME in run(m)


def test_cp_consume_flag_shared_between_cps() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["consume_flag"] = "FL_ledger_settled"

    assert E_CP_CONSUME in run(m)


def test_cp_consume_outcome_missing_set_flag() -> None:
    def m(d: D) -> None:
        # 去掉 shrine_ledger 唯一的效果 set_flag(FL_ledger_settled)
        effects_of(action(d, "AC_archive__shrine_ledger")).clear()

    got = of(static(m), E_CP_CONSUME)
    assert any("AC_archive__shrine_ledger" in i.refs for i in got)


def test_cp_consume_end_scenario_accepted() -> None:
    # F1 的 CP_well 候选只以 end_scenario 收尾，不含 set_flag：必须被接受
    assert E_CP_CONSUME not in run()


def test_cp_consume_set_flag_false_rejected() -> None:
    def m(d: D) -> None:
        for e in effects_of(action(d, "AC_archive__shrine_ledger")):
            e["value"] = False

    assert E_CP_CONSUME in run(m)


# ---- E_CP_SHARED


def test_cp_shared_action_in_two_cps() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["candidates"][2]["action"] = "AC_archive__keep_ledger"

    shared = of(static(m), E_CP_SHARED)
    assert len(shared) == 1
    assert shared[0].refs[0] == "AC_archive__keep_ledger"


def test_cp_shared_same_cp_duplicate_is_not_shared() -> None:
    def m(d: D) -> None:
        c = cp(d, "CP_well")["candidates"]
        c[2]["action"] = c[1]["action"]

    assert E_CP_SHARED not in run(m)


# ---- E_CP_GATED


def _gate_ledger_candidates(d: D, extra: D) -> None:
    for c in cp(d, "CP_ledger")["candidates"]:
        a = action(d, c["action"])
        a["visible_when"] = all_cond(flag_cond("FL_ledger_settled", False), extra)


def test_cp_gated_direct_visible_when() -> None:
    def m(d: D) -> None:
        _gate_ledger_candidates(d, has_cond("KN_ledger_names"))

    assert any("KN_ledger_names" in i.refs for i in of(static(m), E_CP_GATED))


def test_cp_gated_direct_enabled_when_negative_polarity() -> None:
    def m(d: D) -> None:
        for c in cp(d, "CP_ledger")["candidates"]:
            action(d, c["action"])["enabled_when"] = {
                "op": "not",
                "arg": has_cond("KN_missing_count"),
            }

    assert E_CP_GATED in run(m)


def test_cp_gated_direct_via_nested_conclusion_knowledge() -> None:
    # CP_well 的 Kcp 经 CN_well_name -> CN_station_debt 展开，含 KN_ledger_names
    def m(d: D) -> None:
        for c in cp(d, "CP_well")["candidates"]:
            action(d, c["action"])["enabled_when"] = has_cond("KN_ledger_names")

    assert E_CP_GATED in run(m)


def test_cp_gated_direct_unrelated_knowledge_ok() -> None:
    def m(d: D) -> None:
        # KN_well_rope 不在 CP_ledger 的 Kcp 中
        _gate_ledger_candidates(d, has_cond("KN_well_rope"))

    assert E_CP_GATED not in run(m)


def test_cp_gated_indirect_via_action_writer() -> None:
    def m(d: D) -> None:
        _gate_ledger_candidates(d, flag_cond("FL_lamp_lit", False))
        # light_lamp 写 FL_lamp_lit，并授予 CP_ledger 所需知识
        effects_of(action(d, "AC_platform__light_lamp")).append(
            {"type": "grant_knowledge", "k": "KN_ledger_names"}
        )

    gated = of(static(m), E_CP_GATED)
    assert any("AC_platform__light_lamp" in i.refs and "FL_lamp_lit" in i.refs for i in gated)


def test_cp_gated_indirect_via_event_writer() -> None:
    def m(d: D) -> None:
        _gate_ledger_candidates(d, flag_cond("FL_lamp_lit", False))
        # tick 事件 EV_tick_wind 写 FL_lamp_lit
        event(d, "EV_tick_wind")["effects"].append(
            {"type": "grant_knowledge", "k": "KN_missing_count"}
        )

    assert any("EV_tick_wind" in i.refs for i in of(static(m), E_CP_GATED))


def test_cp_gated_indirect_writer_grants_unrelated_knowledge_ok() -> None:
    def m(d: D) -> None:
        _gate_ledger_candidates(d, flag_cond("FL_lamp_lit", False))
        effects_of(action(d, "AC_platform__light_lamp")).append(
            {"type": "grant_knowledge", "k": "KN_well_rope"}
        )

    assert E_CP_GATED not in run(m)


def test_cp_gated_indirect_unrelated_writer_ok() -> None:
    # 条件变量被写，但写入者不授予 Kcp 知识
    def m(d: D) -> None:
        _gate_ledger_candidates(d, flag_cond("FL_lamp_lit", False))

    assert E_CP_GATED not in run(m)


def test_cp_gated_own_candidate_writer_excluded() -> None:
    # 本抉择点候选 burn_ledger 本就写 FL_ledger_settled（候选条件里用到），再授予 Kcp 知识：不报
    def m(d: D) -> None:
        _gate_ledger_candidates(d, has_cond("KN_well_rope"))
        effects_of(action(d, "AC_archive__burn_ledger")).append(
            {"type": "grant_knowledge", "k": "KN_ledger_names"}
        )

    assert E_CP_GATED not in run(m)


def test_cp_gated_other_cp_candidate_writer_still_reported() -> None:
    # 另一抉择点（CP_well）的候选写条件变量并授予 CP_ledger 的 Kcp 知识：仍报
    def m(d: D) -> None:
        _gate_ledger_candidates(d, flag_cond("FL_lamp_lit", False))
        effs = effects_of(action(d, "AC_well__call_child"))
        effs[:0] = [
            {"type": "set_flag", "var": "FL_lamp_lit", "value": True},
            {"type": "grant_knowledge", "k": "KN_ledger_names"},
        ]

    gated = of(static(m), E_CP_GATED)
    assert any("AC_well__call_child" in i.refs and "FL_lamp_lit" in i.refs for i in gated)


def test_cp_gated_non_candidate_writer_still_reported_with_own_candidate_writer() -> None:
    def m(d: D) -> None:
        _gate_ledger_candidates(d, has_cond("KN_well_rope"))
        effects_of(action(d, "AC_archive__burn_ledger")).append(
            {"type": "grant_knowledge", "k": "KN_ledger_names"}
        )
        effs = effects_of(action(d, "AC_platform__light_lamp"))
        effs.append({"type": "set_flag", "var": "FL_ledger_settled", "value": True})
        effs.append({"type": "grant_knowledge", "k": "KN_ledger_names"})

    gated = of(static(m), E_CP_GATED)
    assert [i.refs[2] for i in gated] == ["AC_platform__light_lamp"]


# ---- E_CP_COUNT


def test_cp_count_below_min() -> None:
    assert E_CP_COUNT in run(min_choice_points=3)


def test_cp_count_no_mid() -> None:
    def m(d: D) -> None:
        d["structure"]["archetype_data"]["choice_points"] = [cp(d, "CP_well")]

    assert run(m, min_choice_points=1).count(E_CP_COUNT) == 1


def test_cp_count_no_final() -> None:
    def m(d: D) -> None:
        d["structure"]["archetype_data"]["choice_points"] = [cp(d, "CP_ledger")]

    assert run(m, min_choice_points=1).count(E_CP_COUNT) == 1


def test_cp_count_exactly_min_ok() -> None:
    assert E_CP_COUNT not in run(min_choice_points=2)


def test_static_checks_deterministic() -> None:
    def m(d: D) -> None:
        for f in _ref_cases().values():
            f(d)

    sc = build(m)
    p = InvestigationPlugin(F1_SCALE)
    assert p.static_checks(sc) == p.static_checks(sc)


# ================================================================ graph_checks

ARCHIVE_CANDS = ["AC_archive__burn_ledger", "AC_archive__shrine_ledger", "AC_archive__keep_ledger"]
WELL_CANDS = ["AC_well__call_stationmaster", "AC_well__call_child", "AC_well__call_self"]
WELL_K = ["KN_ledger_names", "KN_well_rope"]


def graph(sc: Scenario, an: Analysis, sc_scale: ScaleConfig = F1_SCALE) -> list[Issue]:
    return InvestigationPlugin(sc_scale).graph_checks(sc, build_index(sc), an)


def _uninferable(sc: Scenario, an: Analysis, cp_id: str) -> list[Issue]:
    return [i for i in of(graph(sc, an), E_CP_UNINFERABLE) if cp_id in i.refs]


def test_uninferable_inferable_state_ok() -> None:
    sc = build()
    _, s = state_at(sc, "SC_well", WELL_K)
    an = analysis([s], menus={logical_key(s): menu_of(WELL_CANDS)})
    assert _uninferable(sc, an, "CP_well") == []


def test_uninferable_any_one_state_suffices() -> None:
    sc = build()
    _, bad = state_at(sc, "SC_well", ["KN_well_rope"])
    _, good = state_at(sc, "SC_well", WELL_K, step=1)
    an = analysis(
        [bad, good],
        menus={logical_key(bad): menu_of(WELL_CANDS), logical_key(good): menu_of(WELL_CANDS)},
    )
    assert _uninferable(sc, an, "CP_well") == []


def test_uninferable_missing_knowledge() -> None:
    sc = build()
    _, s = state_at(sc, "SC_well", ["KN_well_rope"])
    an = analysis([s], menus={logical_key(s): menu_of(WELL_CANDS)})
    assert len(_uninferable(sc, an, "CP_well")) == 1


def test_uninferable_via_alternative_support_set() -> None:
    sc = build()
    _, s = state_at(sc, "SC_well", ["KN_missing_count", "KN_well_rope"])
    an = analysis([s], menus={logical_key(s): menu_of(WELL_CANDS)})
    assert _uninferable(sc, an, "CP_well") == []


def test_uninferable_candidate_greyed() -> None:
    sc = build()
    _, s = state_at(sc, "SC_well", WELL_K)
    menu = menu_of(WELL_CANDS, {"AC_well__call_self": False})
    an = analysis([s], menus={logical_key(s): menu})
    assert len(_uninferable(sc, an, "CP_well")) == 1


def test_uninferable_candidate_not_in_menu() -> None:
    sc = build()
    _, s = state_at(sc, "SC_well", WELL_K)
    an = analysis([s], menus={logical_key(s): menu_of(WELL_CANDS[:2])})
    assert len(_uninferable(sc, an, "CP_well")) == 1


def test_uninferable_wrong_scene() -> None:
    sc = build()
    _, s = state_at(sc, "SC_archive", WELL_K)
    an = analysis([s], menus={logical_key(s): menu_of(WELL_CANDS)})
    assert len(_uninferable(sc, an, "CP_well")) == 1


def test_uninferable_terminal_state_without_menu() -> None:
    sc = build()
    _, s = state_at(sc, "SC_well", WELL_K)
    an = analysis([s])  # 无 menus 键 = 终止状态
    assert len(_uninferable(sc, an, "CP_well")) == 1


def test_uninferable_reports_each_cp_independently() -> None:
    sc = build()
    _, s = state_at(sc, "SC_well", WELL_K)
    an = analysis([s], menus={logical_key(s): menu_of(WELL_CANDS)})
    got = of(graph(sc, an), E_CP_UNINFERABLE)
    assert [i.refs[0] for i in got] == ["CP_ledger"]
    assert got[0].layer == "V4" and got[0].severity == Severity.error


# ---- E_CP_MID_NO_EFFECT


def _mid_issues(sc: Scenario, an: Analysis) -> list[Issue]:
    return of(graph(sc, an), E_CP_MID_NO_EFFECT)


def _mid_setup(
    scenes: dict[str, frozenset[str]],
    events: dict[str, frozenset[str]],
    fired: dict[str, tuple[str, ...]] | None = None,
    enabled: bool = True,
) -> tuple[Scenario, Analysis]:
    """CP_ledger 决策状态 + 三个候选各一条边（各自的目标状态）。"""
    sc = build()
    _, s = state_at(sc, "SC_archive", ["KN_ledger_names"])
    targets = [state_at(sc, "SC_archive", ["KN_ledger_names"], step=i + 1)[1] for i in range(3)]
    key = logical_key(s)
    fired = fired or {}
    edges = [
        edge(a, logical_key(t), fired.get(a, ()))
        for a, t in zip(ARCHIVE_CANDS, targets, strict=True)
    ]
    rs = {logical_key(t): scenes[a] for a, t in zip(ARCHIVE_CANDS, targets, strict=True)}
    rs[key] = frozenset()
    re_ = {logical_key(t): events[a] for a, t in zip(ARCHIVE_CANDS, targets, strict=True)}
    an = analysis(
        [s, *targets],
        menus={key: menu_of(ARCHIVE_CANDS, enabled)},
        edges={key: edges},
        reach_scenes=rs,
        reach_events=re_,
    )
    return sc, an


def _same(v: frozenset[str]) -> dict[str, frozenset[str]]:
    return {a: v for a in ARCHIVE_CANDS}


def test_mid_no_effect_all_same() -> None:
    sc, an = _mid_setup(_same(frozenset({"SC_archive"})), _same(frozenset({"EV_smoke"})))
    assert len(_mid_issues(sc, an)) == 1


def test_mid_effect_scenes_differ() -> None:
    scenes = _same(frozenset({"SC_archive"}))
    scenes["AC_archive__keep_ledger"] = frozenset({"SC_archive", "SC_well"})
    sc, an = _mid_setup(scenes, _same(frozenset()))
    assert _mid_issues(sc, an) == []


def test_mid_effect_reach_events_differ() -> None:
    events = _same(frozenset())
    events["AC_archive__burn_ledger"] = frozenset({"EV_smoke", "EV_bell"})
    sc, an = _mid_setup(_same(frozenset({"SC_archive"})), events)
    assert _mid_issues(sc, an) == []


def test_mid_effect_events_fired_on_edge_differ() -> None:
    sc, an = _mid_setup(
        _same(frozenset({"SC_archive"})),
        _same(frozenset()),
        fired={"AC_archive__burn_ledger": ("EV_smoke",)},
    )
    assert _mid_issues(sc, an) == []


def test_mid_no_effect_when_no_decision_state() -> None:
    sc, an = _mid_setup(_same(frozenset({"SC_archive"})), _same(frozenset()), enabled=False)
    assert len(_mid_issues(sc, an)) == 1


def test_mid_difference_only_counts_where_all_candidates_selectable() -> None:
    scenes = _same(frozenset({"SC_archive"}))
    scenes["AC_archive__keep_ledger"] = frozenset({"SC_well"})
    sc, an = _mid_setup(scenes, _same(frozenset()), enabled=False)
    assert len(_mid_issues(sc, an)) == 1


def test_mid_union_over_multiple_branches() -> None:
    # burn 有两条边（并集 = {A, B}），shrine / keep 各一条（{A, B}）：并集相同 -> 无作用
    sc = build()
    _, s = state_at(sc, "SC_archive", ["KN_ledger_names"])
    t = [state_at(sc, "SC_archive", ["KN_ledger_names"], step=i + 1)[1] for i in range(4)]
    k = [logical_key(x) for x in t]
    key = logical_key(s)
    edges = [
        edge("AC_archive__burn_ledger", k[0]),
        edge("AC_archive__burn_ledger", k[1]),
        edge("AC_archive__shrine_ledger", k[2]),
        edge("AC_archive__keep_ledger", k[3]),
    ]
    a, b = frozenset({"SC_archive"}), frozenset({"SC_well"})
    an = analysis(
        [s, *t],
        menus={key: menu_of(ARCHIVE_CANDS)},
        edges={key: edges},
        reach_scenes={k[0]: a, k[1]: b, k[2]: a | b, k[3]: a | b},
        reach_events={x: frozenset() for x in k},
    )
    assert len(_mid_issues(sc, an)) == 1


def test_mid_final_cp_never_reported() -> None:
    sc, an = _mid_setup(_same(frozenset({"SC_archive"})), _same(frozenset()))
    assert all("CP_well" not in i.refs for i in _mid_issues(sc, an))


# ---- E_REDUNDANCY / E_REDUNDANCY_FINAL


def _red(
    sc: Scenario,
    paths: list[PathUsage],
    sc_scale: ScaleConfig = F1_SCALE,
    k: str | None = None,
) -> dict[str, list[str]]:
    """返回 {码: [知识]}；k 不为 None 时只看该知识（避免其他关键知识的噪声）。"""
    an = analysis([state_at(sc, "SC_platform")[1]], path_usage=paths)
    out: dict[str, list[str]] = {}
    for i in graph(sc, an, sc_scale):
        if i.code in (E_REDUNDANCY, E_REDUNDANCY_FINAL) and (k is None or i.refs[0] == k):
            out.setdefault(i.code, []).append(i.refs[0])
    return out


def _full_paths() -> list[PathUsage]:
    """F1 README 第 5 节：每个关键知识两条独立途径。"""
    return [
        *usage("KN_ledger_names", "AC_platform__read_board", "AC_archive__read_ledger"),
        *usage("KN_missing_count", "AC_platform__count_shoes", "AC_whisper__listen"),
        *usage("KN_well_rope", "AC_archive__find_receipt", "AC_well__measure_rope"),
    ]


def test_redundancy_f1_paths_pass() -> None:
    assert _red(build(), _full_paths()) == {}


def test_redundancy_final_reported_for_final_knowledge() -> None:
    paths = [p for p in _full_paths() if p.src != "AC_well__measure_rope"]
    assert _red(build(), paths) == {E_REDUNDANCY_FINAL: ["KN_well_rope"]}


def test_redundancy_non_final_uses_key_code_and_threshold() -> None:
    def m(d: D) -> None:
        cp(d, "CP_well")["infer_from"] = ["CN_station_debt"]
        action(d, "AC_platform__examine_stairs")["visible_when"] = has_cond("KN_well_rope")

    sc = build(m)
    s = scale(redundancy_key=2, redundancy_final=3)
    one = [p for p in _full_paths() if p.src != "AC_well__measure_rope"]
    assert _red(sc, one, s, "KN_well_rope") == {E_REDUNDANCY: ["KN_well_rope"]}
    # 终局知识阈值 3：只有 2 条途径 -> 报 FINAL
    assert _red(sc, _full_paths(), s, "KN_ledger_names") == {
        E_REDUNDANCY_FINAL: ["KN_ledger_names"]
    }
    assert _red(sc, _full_paths(), s, "KN_well_rope") == {}


def test_redundancy_ineffective_paths_not_counted() -> None:
    paths = _full_paths()
    paths[-1] = usage("KN_well_rope", "AC_well__measure_rope", effective=False)[0]
    assert _red(build(), paths) == {E_REDUNDANCY_FINAL: ["KN_well_rope"]}


def test_redundancy_same_src_counts_once() -> None:
    paths = [
        *_full_paths()[:4],
        *usage("KN_well_rope", "AC_well__measure_rope", "AC_well__measure_rope"),
    ]
    assert _red(build(), paths) == {E_REDUNDANCY_FINAL: ["KN_well_rope"]}


def test_redundancy_no_paths_at_all() -> None:
    assert _red(build(), []) == {
        E_REDUNDANCY_FINAL: ["KN_ledger_names", "KN_missing_count", "KN_well_rope"]
    }


def test_redundancy_same_scene_disjoint_gates_independent() -> None:
    def m(d: D) -> None:
        action(d, "AC_platform__read_board")["visible_when"] = flag_cond("FL_lamp_lit", False)
        action(d, "AC_platform__count_shoes")["visible_when"] = flag_cond("FL_burned", False)

    paths = usage("KN_ledger_names", "AC_platform__read_board", "AC_platform__count_shoes")
    assert _red(build(m), paths, k="KN_ledger_names") == {}


def test_redundancy_same_scene_overlapping_gates_not_independent() -> None:
    def m(d: D) -> None:
        # visible_when 与 enabled_when 的变量合并计入 gates
        action(d, "AC_platform__read_board")["visible_when"] = flag_cond("FL_lamp_lit", False)
        action(d, "AC_platform__count_shoes")["enabled_when"] = flag_cond("FL_lamp_lit", False)

    paths = usage("KN_ledger_names", "AC_platform__read_board", "AC_platform__count_shoes")
    assert _red(build(m), paths, k="KN_ledger_names") == {E_REDUNDANCY_FINAL: ["KN_ledger_names"]}


def test_redundancy_gates_include_has_progress_item() -> None:
    pg_a = {"op": "progress_cmp", "var": "PG_descent", "cmp": "ge", "value": 1}
    pg_b = {"op": "progress_cmp", "var": "PG_descent", "cmp": "lt", "value": 2}
    it = {"op": "item_cmp", "var": "IT_old_ticket", "cmp": "ge", "value": 1}
    for cond_a, cond_b in [
        (has_cond("KN_well_rope"), has_cond("KN_well_rope")),
        (pg_a, pg_b),
        (it, it),
    ]:

        def m(d: D, a: D = cond_a, b: D = cond_b) -> None:
            action(d, "AC_platform__read_board")["visible_when"] = a
            action(d, "AC_platform__count_shoes")["visible_when"] = b

        paths = usage("KN_ledger_names", "AC_platform__read_board", "AC_platform__count_shoes")
        assert _red(build(m), paths, k="KN_ledger_names") != {}


def test_redundancy_gates_ignore_non_variable_conditions() -> None:
    # clock_cmp 不进入 gates
    clock = {"op": "clock_cmp", "cmp": "ge", "value": 0}

    def m(d: D) -> None:
        action(d, "AC_platform__read_board")["visible_when"] = clock
        action(d, "AC_platform__count_shoes")["visible_when"] = clock

    paths = usage("KN_ledger_names", "AC_platform__read_board", "AC_platform__count_shoes")
    assert _red(build(m), paths, k="KN_ledger_names") == {}


def test_redundancy_global_event_top_is_same_scene() -> None:
    # EV_lamp_flicker 是全局条件事件，when 引用 FL_lamp_lit
    def overlap(d: D) -> None:
        action(d, "AC_archive__read_ledger")["visible_when"] = flag_cond("FL_lamp_lit", False)

    paths = usage("KN_ledger_names", "EV_lamp_flicker", "AC_archive__read_ledger")
    assert _red(build(overlap), paths, k="KN_ledger_names") == {
        E_REDUNDANCY_FINAL: ["KN_ledger_names"]
    }
    # gates 不相交 -> 独立
    assert _red(build(), paths, k="KN_ledger_names") == {}


def test_redundancy_global_tick_event_independent() -> None:
    paths = usage("KN_ledger_names", "EV_tick_wind", "AC_archive__read_ledger")
    assert _red(build(), paths, k="KN_ledger_names") == {}


def test_redundancy_local_event_scene() -> None:
    # EV_platform__footprints：场景 SC_platform，gates {KN_platform__wet_soles}
    paths = usage("KN_ledger_names", "EV_platform__footprints", "AC_archive__read_ledger")
    assert _red(build(), paths, k="KN_ledger_names") == {}  # 不同场景

    def same_scene_overlap(d: D) -> None:
        action(d, "AC_platform__read_board")["visible_when"] = has_cond("KN_platform__wet_soles")

    paths = usage("KN_ledger_names", "EV_platform__footprints", "AC_platform__read_board")
    assert _red(build(same_scene_overlap), paths, k="KN_ledger_names") == {
        E_REDUNDANCY_FINAL: ["KN_ledger_names"]
    }
    # 同场景但 gates 不相交
    assert _red(build(), paths, k="KN_ledger_names") == {}


def test_redundancy_threshold_three_needs_pairwise_independence() -> None:
    s3 = scale(redundancy_final=3, redundancy_key=3)
    ok = usage(
        "KN_ledger_names",
        "AC_platform__read_board",
        "AC_archive__read_ledger",
        "AC_well__measure_rope",
    )
    assert _red(build(), ok, s3, "KN_ledger_names") == {}

    def m(d: D) -> None:
        # p、r 同在 SC_platform 且 gates 相交；q 在 SC_archive：p-q、q-r 独立，p-r 不独立
        action(d, "AC_platform__read_board")["visible_when"] = flag_cond("FL_lamp_lit", False)
        action(d, "AC_platform__count_shoes")["visible_when"] = flag_cond("FL_lamp_lit", False)

    bad = usage(
        "KN_ledger_names",
        "AC_platform__read_board",
        "AC_archive__read_ledger",
        "AC_platform__count_shoes",
    )
    assert _red(build(m), bad, s3, "KN_ledger_names") == {E_REDUNDANCY_FINAL: ["KN_ledger_names"]}
    # 同一组在阈值 2 下成立
    s2 = scale(redundancy_final=2, redundancy_key=2)
    assert _red(build(m), bad, s2, "KN_ledger_names") == {}


def test_redundancy_threshold_zero_and_one() -> None:
    s0 = scale(redundancy_final=0, redundancy_key=0)
    assert _red(build(), [], s0) == {}
    s1 = scale(redundancy_final=1, redundancy_key=1)
    assert len(_red(build(), [], s1)[E_REDUNDANCY_FINAL]) == 3
    one = usage("KN_ledger_names", "AC_platform__read_board")
    assert _red(build(), one, s1, "KN_ledger_names") == {}


def test_redundancy_only_key_knowledge_checked() -> None:
    # KN_platform__wet_soles 不是关键知识：没有途径也不报
    assert _red(build(), _full_paths(), k="KN_platform__wet_soles") == {}


def test_graph_checks_order_and_determinism() -> None:
    sc = build()
    an = analysis([state_at(sc, "SC_platform")[1]])
    a = graph(sc, an)
    assert a == graph(sc, an)
    order = [i.code for i in a]
    assert (
        order.index(E_CP_UNINFERABLE)
        < order.index(E_CP_MID_NO_EFFECT)
        < order.index(E_REDUNDANCY_FINAL)
    )


# ================================================================ informed_choice


def test_informed_choice_inferable_returns_correct() -> None:
    sc = build()
    idx, s = state_at(sc, "SC_well", WELL_K)
    got = InvestigationPlugin(F1_SCALE).informed_choice(sc, idx, s, list(WELL_CANDS))
    assert got == "AC_well__call_stationmaster"


def test_informed_choice_mid_cp() -> None:
    sc = build()
    idx, s = state_at(sc, "SC_archive", ["KN_missing_count"])
    got = InvestigationPlugin(F1_SCALE).informed_choice(sc, idx, s, list(ARCHIVE_CANDS))
    assert got == "AC_archive__shrine_ledger"


def test_informed_choice_not_inferable_returns_none() -> None:
    sc = build()
    plugin = InvestigationPlugin(F1_SCALE)
    idx, s = state_at(sc, "SC_well", ["KN_well_rope"])
    assert plugin.informed_choice(sc, idx, s, list(WELL_CANDS)) is None
    idx, s = state_at(sc, "SC_archive")
    assert plugin.informed_choice(sc, idx, s, list(ARCHIVE_CANDS)) is None


def test_informed_choice_candidate_subset_with_correct() -> None:
    sc = build()
    idx, s = state_at(sc, "SC_well", WELL_K)
    got = InvestigationPlugin(F1_SCALE).informed_choice(
        sc, idx, s, ["AC_well__call_child", "AC_well__call_stationmaster"]
    )
    assert got == "AC_well__call_stationmaster"


def test_informed_choice_subset_without_correct_returns_none() -> None:
    sc = build()
    idx, s = state_at(sc, "SC_well", WELL_K)
    got = InvestigationPlugin(F1_SCALE).informed_choice(
        sc, idx, s, ["AC_well__call_child", "AC_well__call_self"]
    )
    assert got is None


def test_informed_choice_not_a_candidate_returns_none() -> None:
    sc = build()
    idx, s = state_at(sc, "SC_well", WELL_K)
    plugin = InvestigationPlugin(F1_SCALE)
    assert plugin.informed_choice(sc, idx, s, ["AC_well__cut_rope", "AC_well__wait"]) is None
    assert plugin.informed_choice(sc, idx, s, []) is None


def test_informed_choice_candidates_spanning_two_cps_returns_none() -> None:
    sc = build()
    idx, s = state_at(sc, "SC_well", WELL_K)
    got = InvestigationPlugin(F1_SCALE).informed_choice(
        sc, idx, s, ["AC_well__call_stationmaster", "AC_archive__shrine_ledger"]
    )
    assert got is None


# ---- scale 只读属性


def test_scale_property_readonly() -> None:
    plugin = InvestigationPlugin(F1_SCALE)
    assert plugin.scale == F1_SCALE
    with pytest.raises(AttributeError):
        plugin.scale = scale(redundancy_key=0)  # type: ignore[misc]


# ---- C0-v2 §3.7–3.8、§6.5


def _summary(d: D) -> None:
    knowledge = d["qualities"]["knowledge"]
    knowledge.append(
        {
            **knowledge[0],
            "id": "KN_summary",
            "summary_of": ["KN_ledger_names", "KN_missing_count"],
        }
    )


@pytest.mark.parametrize(
    ("proof", "gate", "blocked"),
    [
        ("KN_ledger_names", "KN_summary", True),
        ("KN_summary", "KN_missing_count", True),
        ("KN_summary", "KN_summary", True),
        ("KN_summary", "KN_well_rope", False),
        ("KN_well_rope", "KN_summary", False),
    ],
)
@pytest.mark.parametrize("direct", [True, False])
def test_gate_expands_proof_on_both_sides(
    proof: str, gate: str, blocked: bool, direct: bool
) -> None:
    def mutate(d: D) -> None:
        _summary(d)
        conclusion(d, "CN_station_debt")["support_sets"] = [[proof]]
        if direct:
            _gate_ledger_candidates(d, has_cond(gate))
        else:
            _gate_ledger_candidates(d, flag_cond("FL_lamp_lit", False))
            effects_of(action(d, "AC_platform__light_lamp")).append(
                {"type": "grant_knowledge", "k": gate}
            )

    assert (E_CP_GATED in run(mutate)) == blocked


def test_summary_requires_one_source_and_materials_inherit_final_threshold() -> None:
    def mutate(d: D) -> None:
        _summary(d)
        conclusion(d, "CN_well_name")["support_sets"] = [["KN_summary"]]

    sc = build(mutate)
    config = scale(redundancy_key=1, redundancy_final=2)
    summary = usage("KN_summary", "EV_summary")
    assert _red(sc, _full_paths(), config) == {E_REDUNDANCY_FINAL: ["KN_summary"]}
    assert _red(sc, [*summary, *_full_paths()], config) == {}
    assert _red(sc, [*summary, *_full_paths()[1:]], config) == {
        E_REDUNDANCY_FINAL: ["KN_ledger_names"]
    }
    # 推理仍需要实际持有摘要，材料齐全不能直接推理。
    _, state = state_at(sc, "SC_well", ["KN_ledger_names", "KN_missing_count"])
    an = analysis([state], menus={logical_key(state): menu_of(WELL_CANDS)})
    assert _uninferable(sc, an, "CP_well")


def test_shared_material_inherits_stricter_ordinary_threshold_for_custom_scales() -> None:
    def mutate(d: D) -> None:
        _summary(d)
        conclusion(d, "CN_station_debt")["support_sets"] = [["KN_summary"]]

    # 两个材料既支撑 mid 也支撑 final，井绳只支撑 final。
    sc = build(mutate)
    config = scale(redundancy_key=2, redundancy_final=1)
    paths = [*usage("KN_summary", "EV_summary"), *_full_paths()[1:-1]]
    assert _red(sc, paths, config) == {E_REDUNDANCY: ["KN_ledger_names"]}


def test_nonkey_summary_still_must_be_obtainable() -> None:
    sc = build(_summary)
    assert _red(sc, _full_paths()) == {E_REDUNDANCY: ["KN_summary"]}
    assert _red(sc, [*_full_paths(), *usage("KN_summary", "EV_summary")]) == {}


@pytest.mark.parametrize("only", ["CP_ledger", "CP_well"])
def test_acts_test_only_exempts_mid(only: str) -> None:
    def mutate(d: D) -> None:
        d["structure"]["archetype_data"]["choice_points"] = [cp(d, only)]

    issues = InvestigationPlugin(ACTS_TEST_SCALE).static_checks(build(mutate))
    assert (E_CP_COUNT in codes(issues)) == (only == "CP_ledger")


@pytest.mark.parametrize("case", ["ok", "wrong_wins", "no_win", "hook_only", "split_evidence"])
def test_final_effect_requires_one_inferable_baseline_state(case: str) -> None:
    sc = build()
    _, question = state_at(sc, "SC_well", WELL_K)
    _, unknown = state_at(sc, "SC_well")
    _, win = state_at(sc, "SC_well", ended="ED_true_name")
    _, live = state_at(sc, "SC_well", ended="ED_survive_dawn")
    q, u, w, survived = map(logical_key, (question, unknown, win, live))
    branches = [
        edge(WELL_CANDS[0], survived, outcome=Outcome.failure),
        edge(WELL_CANDS[0], w),
        edge(WELL_CANDS[1], survived),
        edge(WELL_CANDS[2], survived),
        replace(edge(WELL_CANDS[2], survived), target=None, fault=E_FAULT_REACHABLE),
    ]
    actual = branches.copy()
    if case == "wrong_wins":
        actual.append(edge(WELL_CANDS[2], w, outcome=Outcome.failure))
    if case in ("no_win", "split_evidence"):
        actual.pop(1)
    an = analysis(
        [question, unknown, win, live],
        menus={q: menu_of(WELL_CANDS), u: menu_of(WELL_CANDS)},
        edges={q: actual, u: branches if case == "split_evidence" else []},
        dist_true={q: 1, w: 0},
        dist_safe={q: 1, w: 0, survived: 0},
        baseline={q, u, w, survived} if case != "hook_only" else {u, survived},
    )
    issues = graph(sc, an)
    assert bool(of(issues, E_CP_FINAL_NO_EFFECT)) == (case != "ok")
    assert bool(_uninferable(sc, an, "CP_well")) == (case == "hook_only")
    assert bool(of(issues, E_CP_FINAL_BYPASS)) == (case == "wrong_wins")


def test_final_bypass_checks_all_openings_and_preserves_answers() -> None:
    sc = build()
    _, start = state_at(sc, "SC_well", WELL_K)
    _, hook = state_at(sc, "SC_platform")
    _, alt = state_at(sc, "SC_well")
    _, win = state_at(sc, "SC_well", ended="ED_true_name")
    s, h, a, w = map(logical_key, (start, hook, alt, win))
    ctx = EntryContext(hooks=frozenset({"HK_test"}))
    answers = (("check:AC_platform__wait", Outcome.partial),)
    an = analysis(
        [start, hook, alt, win],
        entries=((EntryContext(), s), (ctx, h)),
        baseline={s, w},
        edges={
            s: [edge(WELL_CANDS[0], w)],
            h: [replace(edge("AC_platform__wait", a), trace=answers)],
            a: [edge(WELL_CANDS[0], w), edge("AC_well__wait", w)],
        },
        dist_true={s: 1, h: 2, a: 1, w: 0},
    )
    (issue,) = of(graph(sc, an), E_CP_FINAL_BYPASS)
    assert issue.layer == "V4" and issue.trace is not None
    assert [(step.action, step.answers, step.entry_context) for step in issue.trace] == [
        ("AC_platform__wait", answers, ctx),
        ("AC_well__wait", (), None),
    ]


@pytest.mark.parametrize(
    "case",
    [
        "distinct",
        "same",
        "wrong_empty",
        "correct_empty",
        "doomed",
        "terminal",
        "same_act",
        "uninferable",
        "hook_only",
        "branch_union",
    ],
)
def test_cross_act_profiles_only_include_live_non_doomed_later_scenes(case: str) -> None:
    def mutate(d: D) -> None:
        acts = d["structure"]["acts"]
        acts.append({**acts[0], "id": "AT_next", "order": 1, "entry_scenes": ["SC_well"]})
        for scene in d["scenes"]:
            if scene["id"] in {"SC_platform", "SC_well"} and case != "same_act":
                scene["act"] = "AT_next"

    sc = build(mutate)
    evidence = [] if case == "uninferable" else ["KN_ledger_names"]
    _, mid = state_at(sc, "SC_archive", evidence)
    _, before = state_at(sc, "SC_archive", evidence, step=1)
    _, good = state_at(sc, "SC_well")
    _, other = state_at(sc, "SC_platform", ended="ED_survive_dawn" if case == "terminal" else None)
    _, finish = state_at(sc, "SC_archive", ended="ED_survive_dawn")
    m, b, g, o, f = map(logical_key, (mid, before, good, other, finish))
    wrong, right, spare = ARCHIVE_CANDS
    branches = [edge(right, f if case == "correct_empty" else b), edge(spare, f)]
    if case == "wrong_empty":
        branches.append(edge(wrong, f))
    elif case == "same":
        branches.append(edge(wrong, g, ("EV_smoke",)))
    else:
        branches.append(edge(wrong, o))
    if case == "branch_union":
        branches.extend([edge(wrong, g, outcome=Outcome.failure), edge(right, o)])
    distances = {m: 3, b: 2, g: 1, f: 0}
    if case != "doomed":
        distances[o] = 0 if case == "terminal" else 1
    an = analysis(
        [mid, before, finish, good, other],
        menus={m: menu_of(ARCHIVE_CANDS)},
        edges={m: branches, b: [edge("AC_archive__wait", g)]},
        dist_safe=distances,
        baseline={f} if case == "hook_only" else None,
    )
    issues = graph(sc, an, scale(requires_cross_act_cp=True))
    assert bool(of(issues, E_CP_CROSS_ACT)) == (case != "distinct")
    assert E_CP_CROSS_ACT not in codes(graph(sc, an))
    if case == "hook_only":
        assert E_CP_MID_NO_EFFECT in codes(issues)
