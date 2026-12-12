"""四种策略的逐条行为测试（C0 13.5）。在 F1 上手工构造状态，直接调用 ``choose``。"""

from __future__ import annotations

import copy
from random import Random
from typing import Any

import pytest
from sim_helpers import F1_SCALE, build, scene_dict, state_at

import aimud.interpreter as interp
from aimud.contracts.analysis import Analysis, Edge
from aimud.contracts.enums import Outcome
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import RunContext
from aimud.contracts.state import ScenarioIndex, State, logical_key
from aimud.sim.policies import (
    GreedyExplorerPolicy,
    InformedPolicy,
    RandomPolicy,
    SpeedrunnerPolicy,
    build_static,
    derive_seed,
)
from aimud.validator.plugins.investigation import InvestigationPlugin

SC = build()
PLUGIN = InvestigationPlugin(F1_SCALE)
LEDGER_CANDS = ["AC_archive__burn_ledger", "AC_archive__shrine_ledger", "AC_archive__keep_ledger"]
LEDGER_DONE = ("FL_ledger_settled",)


def choose(
    policy: GreedyExplorerPolicy | InformedPolicy | RandomPolicy,
    sc: Scenario,
    idx: ScenarioIndex,
    s: State,
    seed: int = 0,
    tried: set[str] | None = None,
) -> str:
    policy.bind(sc, idx, None, PLUGIN)
    ctx = RunContext(tried=set(tried or ()))
    return policy.choose(sc, idx, s, interp.menu(sc, idx, s), Random(seed), ctx)


def greedy(s_args: tuple[Any, ...], **kw: Any) -> str:
    sc, idx, s = s_args
    return choose(GreedyExplorerPolicy(), sc, idx, s, **kw)


def at(
    scene: str, knowledge: tuple[str, ...] = (), **kw: Any
) -> tuple[Scenario, ScenarioIndex, State]:
    idx, s = state_at(SC, scene, knowledge, **kw)
    return SC, idx, s


def test_derive_seed_is_stable_hash_and_distinct() -> None:
    assert derive_seed(1, "greedy", 0, "p") == derive_seed(1, "greedy", 0, "p")
    seeds = {
        derive_seed(1, p, i, st) for p in ("greedy", "informed") for i in (0, 1) for st in "po"
    }
    assert len(seeds) == 8


def test_random_policy_uniform_over_menu_order() -> None:
    sc, idx, s = at("SC_platform")
    # 可选非展示行为按菜单顺序：descend 因 progress 不足被灰掉
    a_list = [
        "AC_platform__read_board",
        "AC_platform__count_shoes",
        "AC_platform__examine_stairs",
        "AC_platform__to_archive",
        "AC_platform__answer_voice",
        "AC_platform__light_lamp",
    ]
    for seed in range(5):
        assert choose(RandomPolicy(), sc, idx, s, seed) == Random(seed).choice(a_list)


# ------------------------------------------------------------------ seek


def test_seek_answers_in_place() -> None:
    args = at("SC_archive", ("KN_ledger_names",))
    for seed in range(5):
        assert greedy(args, seed=seed) == Random(seed).choice(LEDGER_CANDS)


def test_seek_navigates_along_shortest_path() -> None:
    # 在站台、已可推出 CN_station_debt → 目标 CP_ledger 在档案室，下一跳 SC_archive
    assert greedy(at("SC_platform", ("KN_ledger_names",))) == "AC_platform__to_archive"
    # 在井边、目标 CP_ledger：静态图上井无出边，无路 → 回落到探索（第一个 NEW：measure_rope）
    assert greedy(at("SC_well", ("KN_ledger_names",))) == "AC_well__measure_rope"


def _diamond() -> Scenario:
    """SC_archive → SC_platform → SC_well 与 SC_archive → SC_extra → SC_well 两条等长路径。

    SC_extra 在 scenes 中排在 SC_platform 之后，但其入口行为在档案室菜单中排在 back 之前。
    """
    d = build().model_dump(mode="json")
    platform = scene_dict(d, "SC_platform")
    archive = scene_dict(d, "SC_archive")
    descend = copy.deepcopy(next(a for a in platform["actions"] if a["id"].endswith("descend")))
    descend["id"] = "AC_extra__go_well"
    descend["enabled_when"] = None
    to_extra = copy.deepcopy(next(a for a in platform["actions"] if a["id"].endswith("to_archive")))
    to_extra["id"] = "AC_archive__to_extra"
    for _, block in to_extra["outcomes"]:
        for e in block["effects"]:
            if e["type"] == "move_to":
                e["scene"] = "SC_extra"
    archive["actions"].insert(0, to_extra)
    extra = copy.deepcopy(archive)
    extra.update(id="SC_extra", actions=[descend])
    d["scenes"].append(extra)
    return Scenario.model_validate(d)


def test_seek_shortest_path_tie_uses_scene_declaration_order() -> None:
    sc = _diamond()
    st = build_static(sc)
    assert st.dist_to["SC_well"]["SC_archive"] == 2
    assert set(st.graph["SC_archive"]) == {"SC_platform", "SC_extra"}
    # 步数 ≥ ticks-1 格 → CP_well due；CP_ledger 已消耗
    idx, s = state_at(sc, "SC_archive", step=6, flags_on=LEDGER_DONE)
    # 菜单顺序里 to_extra 在 back 之前，但 SC_platform 在 scenes 中更靠前
    assert choose(GreedyExplorerPolicy(), sc, idx, s) == "AC_archive__back"


# ------------------------------------------------------------------ due


def test_due_conditions_and_consume_flag() -> None:
    p = GreedyExplorerPolicy()
    st = build_static(SC)

    def due(s: State, idx: ScenarioIndex) -> int | None:
        return p.due(SC, idx, s, st)

    idx, s = state_at(SC, "SC_platform")
    assert due(s, idx) is None  # 无知识、时间未到
    idx, s = state_at(SC, "SC_platform", ("KN_ledger_names",))
    assert due(s, idx) == 0  # (a) 可推出
    idx, s = state_at(SC, "SC_platform", step=5)
    assert due(s, idx) is None  # completed_ticks = 2 < ticks-1 = 3
    idx, s = state_at(SC, "SC_platform", step=6)
    assert due(s, idx) == 0  # (b) completed_ticks = 3 ≥ 3
    # consume_flag 置位后跳过该抉择点
    idx, s = state_at(SC, "SC_platform", ("KN_ledger_names",), flags_on=LEDGER_DONE)
    assert due(s, idx) is None
    idx, s = state_at(SC, "SC_platform", step=6, flags_on=LEDGER_DONE)
    assert due(s, idx) == 1


def test_consumed_cp_not_answered_again() -> None:
    sc, idx, s = at("SC_archive", ("KN_ledger_names",), flags_on=LEDGER_DONE)
    out = greedy((sc, idx, s))
    assert out not in LEDGER_CANDS


# ------------------------------------------------------------------ 探索 2–4


def test_explore_prefers_new_knowledge_untried_then_menu_order() -> None:
    args = at("SC_platform")
    assert greedy(args) == "AC_platform__read_board"  # 步骤 2：NEW，菜单第一个
    assert greedy(args, tried={"AC_platform__read_board"}) == "AC_platform__count_shoes"
    # NEW 全部试过 → 仍取 NEW 的第一个
    both = {"AC_platform__read_board", "AC_platform__count_shoes"}
    assert greedy(args, tried=both) == "AC_platform__read_board"


def test_explore_step3_untried_in_menu_order_and_step4_random() -> None:
    held = ("KN_ledger_names", "KN_missing_count", "KN_platform__wet_soles")
    sc, idx, s = at("SC_platform", held, flags_on=LEDGER_DONE)  # 无 NEW、无 due
    rest = [
        "AC_platform__read_board",
        "AC_platform__count_shoes",
        "AC_platform__examine_stairs",
        "AC_platform__to_archive",
        "AC_platform__answer_voice",
        "AC_platform__light_lamp",
    ]
    assert greedy((sc, idx, s)) == rest[0]
    assert greedy((sc, idx, s), tried=set(rest[:2])) == rest[2]
    for seed in range(4):
        assert greedy((sc, idx, s), seed=seed, tried=set(rest)) == Random(seed).choice(rest)


def test_explore_never_picks_choice_candidates() -> None:
    sc, idx, s = at("SC_archive")
    assert greedy((sc, idx, s)) not in LEDGER_CANDS
    assert greedy((sc, idx, s)) == "AC_archive__read_ledger"


# ------------------------------------------------------------------ 知情型


def test_informed_picks_correct_when_derivable() -> None:
    sc, idx, s = at("SC_archive", ("KN_ledger_names",))
    for seed in range(8):
        assert choose(InformedPolicy(), sc, idx, s, seed) == "AC_archive__shrine_ledger"


def test_informed_equals_greedy_when_not_derivable() -> None:
    # 时间到期但无知识：due 但不可推出 → 知情型回落到同一随机流上的均匀随机
    sc, idx, s = at("SC_archive", step=6)
    for seed in range(8):
        g = choose(GreedyExplorerPolicy(), sc, idx, s, seed)
        i = choose(InformedPolicy(), sc, idx, s, seed)
        assert g == i == Random(seed).choice(LEDGER_CANDS)


def test_informed_equals_greedy_outside_choice_points() -> None:
    for scene in ("SC_platform", "SC_well", "SC_whisper"):
        sc, idx, s = at(scene)
        for seed in range(3):
            assert choose(InformedPolicy(), sc, idx, s, seed) == choose(
                GreedyExplorerPolicy(), sc, idx, s, seed
            )


# ------------------------------------------------------------------ 速通型

T1, T2, T3 = (("t1",), ("t2",), ("t3",))


def _analysis(
    s: State, edges: list[Edge], dist_true: dict[Any, int], dist_safe: dict[Any, int]
) -> Analysis:
    key = logical_key(s)
    return Analysis(
        state_count=1,
        s0=key,
        states={key: s},
        edges={key: edges},
        menus={},
        dist_true=dist_true,
        dist_safe=dist_safe,
        reach_scenes={},
        reach_events={},
        text_usage=[],
        path_usage=[],
    )


def _edge(action: str, target: Any) -> Edge:
    return Edge(action, Outcome.success, (), target, (), None)


def _speed(edges: list[Edge], dist_true: dict[Any, int], dist_safe: dict[Any, int]) -> str:
    sc, idx, s = at("SC_platform")
    pol = SpeedrunnerPolicy()
    pol.bind(sc, idx, _analysis(s, edges, dist_true, dist_safe), PLUGIN)
    menu = interp.menu(sc, idx, s)
    return pol.choose(sc, idx, s, menu, Random(0), RunContext())


def test_speedrunner_picks_min_time_plus_dist() -> None:
    edges = [
        _edge("AC_platform__read_board", T1),
        _edge("AC_platform__to_archive", T2),
        _edge("AC_platform__to_archive", T3),  # 多分支取最小
    ]
    assert _speed(edges, {T1: 5, T2: 9, T3: 2}, {}) == "AC_platform__to_archive"


def test_speedrunner_tie_takes_declaration_order() -> None:
    edges = [_edge("AC_platform__count_shoes", T1), _edge("AC_platform__to_archive", T2)]
    assert _speed(edges, {T1: 3, T2: 3}, {}) == "AC_platform__count_shoes"


def test_speedrunner_falls_back_to_dist_safe_then_first() -> None:
    edges = [_edge("AC_platform__read_board", T1), _edge("AC_platform__to_archive", T2)]
    # dist_true 全不可达 → 用 dist_safe
    assert _speed(edges, {}, {T1: 7, T2: 4}) == "AC_platform__to_archive"
    # 都不可达 → 声明顺序第一个
    assert _speed(edges, {}, {}) == "AC_platform__read_board"


def test_speedrunner_needs_analysis() -> None:
    sc, idx, s = at("SC_platform")
    pol = SpeedrunnerPolicy()
    pol.bind(sc, idx, None, PLUGIN)
    with pytest.raises(RuntimeError):
        pol.choose(sc, idx, s, interp.menu(sc, idx, s), Random(0), RunContext())
