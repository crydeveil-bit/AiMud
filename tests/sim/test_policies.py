"""五种策略的逐条行为测试（C0 13.5、C0-v2 12.2）。在 F1 上手工构造状态，直接调用 ``choose``。"""

from __future__ import annotations

import copy
from dataclasses import replace
from random import Random
from typing import Any
from unittest.mock import Mock

import pytest
from sim_helpers import F1_SCALE, build, scene_dict, state_at

import aimud.interpreter as interp
from aimud.contracts import issues as codes
from aimud.contracts.analysis import Analysis, Edge
from aimud.contracts.enums import Outcome
from aimud.contracts.hashing import stable_hash
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import RunContext
from aimud.contracts.state import LogicalKey, ScenarioIndex, State, logical_key
from aimud.sim.policies import (
    EvacuatePolicy,
    GreedyExplorerPolicy,
    InformedPolicy,
    RandomPolicy,
    SpeedrunnerPolicy,
    build_static,
    derive_seed,
    evacuation,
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
    seeds = set()
    for name in ("greedy", "informed", "random", "speedrunner", "evacuate"):
        for i in (0, 1):
            for stream in ("p", "o"):
                seed = derive_seed(1, name, i, stream)
                key = "informed" if name == "greedy" else name
                assert seed == stable_hash(1, key, i, stream)
                seeds.add(seed)
    assert len(seeds) == 16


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
    an = Mock(spec=Analysis)
    an.edges.side_effect = {key: tuple(edges)}.__getitem__
    an.dist_true.side_effect = dist_true.get
    an.dist_safe.side_effect = dist_safe.get
    an.dist_act_true.side_effect = dist_true.get
    return an


def _edge(action: str, target: Any) -> Edge:
    return Edge(action, Outcome.success, (), target, (), None, False, None)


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


# ------------------------------------------------------------------ 13.5 修订：时间紧迫与就地停留


def _analysis_with_dist(s: State, dist_true: dict[Any, int]) -> Analysis:
    an = _analysis(s, [], {k: 100 for k in dist_true}, {})
    an.dist_act_true.side_effect = dist_true.get
    return an


def _due(analysis: Analysis | None, s: State, idx: ScenarioIndex) -> int | None:
    p = GreedyExplorerPolicy()
    p.bind(SC, idx, analysis, PLUGIN)
    return p.due(SC, idx, s, build_static(SC))


def test_due_b_uses_dist_act_true_plus_one_tick() -> None:
    # F1：ticks=4, steps_per_tick=2 → total_steps=8；dist_act_true=3 时阈值 8-step <= 3+2
    idx, s3 = state_at(SC, "SC_platform", step=3)
    _, s2 = state_at(SC, "SC_platform", step=2)
    an = _analysis_with_dist(s3, {logical_key(s3): 3, logical_key(s2): 3})
    assert _due(an, s3, idx) == 0  # 5 <= 5；旧口径 completed_ticks=1 < 3 不会 due
    assert _due(an, s2, idx) is None  # 6 > 5：早一步不 due


def test_due_b_falls_back_when_no_local_distance_or_no_analysis() -> None:
    idx, s6 = state_at(SC, "SC_platform", step=6)
    _, s5 = state_at(SC, "SC_platform", step=5)
    an = _analysis_with_dist(s6, {})  # 两个状态都没有本幕距离
    for analysis in (an, None):
        assert _due(analysis, s6, idx) == 0  # completed_ticks = 3 >= 3
        assert _due(analysis, s5, idx) is None  # completed_ticks = 2


def _boat_scenario() -> Scenario:
    """档案室候选需 FL_boat；``hire_boat`` 是检定行为（失败不置位）。

    菜单：answer_voice（enter_interrupt）、read_ledger、find_receipt、hire_boat、
    burn / shrine / keep（灰）、back（move_to）、look_portrait（展示）。
    """
    d = build().model_dump(mode="json")
    d["qualities"]["flags"].append(
        {
            "id": "FL_boat",
            "act": "AT_main",
            "reversible": True,
            "initial": False,
            "note": "已雇到船",
        }
    )
    platform, archive = scene_dict(d, "SC_platform"), scene_dict(d, "SC_archive")
    by_id = {a["id"]: a for a in archive["actions"]}
    for cand in LEDGER_CANDS:
        by_id[cand]["enabled_when"] = {"op": "flag", "var": "FL_boat", "value": True}
    voice = copy.deepcopy(next(a for a in platform["actions"] if a["id"].endswith("answer_voice")))
    voice["id"] = "AC_archive__answer_voice"
    hire = copy.deepcopy(by_id["AC_archive__read_ledger"])
    hire.update(id="AC_archive__hire_boat", repeat="repeatable")
    for outcome, block in hire["outcomes"]:
        block["cost_tags"] = []
        block["effects"] = (
            [{"type": "set_flag", "var": "FL_boat", "value": True}] if outcome == "success" else []
        )
    acts = archive["actions"]
    acts.insert(0, voice)
    acts.insert(4, hire)
    return Scenario.model_validate(d)


BOAT = _boat_scenario()
STAY_POOL = ["AC_archive__read_ledger", "AC_archive__find_receipt", "AC_archive__hire_boat"]


def _stay(seed: int = 0, tried: set[str] | None = None) -> str:
    idx, s = state_at(BOAT, "SC_archive", ("KN_ledger_names",))
    return choose(GreedyExplorerPolicy(), BOAT, idx, s, seed, tried)


def test_stay_in_place_priority_tiers() -> None:
    # 档 1：NEW 且未试过（find_receipt 授予未持有的 KN_well_rope；read_ledger 的知识已持有）
    assert _stay() == "AC_archive__find_receipt"
    # 档 2：无 NEW 可取 → 按菜单顺序第一个未试过的
    assert _stay(tried={"AC_archive__find_receipt"}) == "AC_archive__read_ledger"
    assert (
        _stay(tried={"AC_archive__find_receipt", "AC_archive__read_ledger"})
        == "AC_archive__hire_boat"
    )
    # 档 3：全试过 → 在 S 中按菜单顺序均匀随机；move_to / enter_interrupt 行为永不入选
    for seed in range(10):
        assert _stay(seed, set(STAY_POOL)) == Random(seed).choice(STAY_POOL)


def test_stay_excludes_move_and_interrupt_and_returns_none_when_empty() -> None:
    idx, s = state_at(BOAT, "SC_archive", ("KN_ledger_names",))
    st = build_static(BOAT)
    assert "AC_archive__answer_voice" in st.leaves
    assert st.move_targets["AC_archive__back"] == {"SC_platform"}
    p = GreedyExplorerPolicy()
    only_leaving = ["AC_archive__answer_voice", "AC_archive__back"]
    assert p.seek(BOAT, idx, s, only_leaving, Random(0), st, set()) is None
    # 此时 choose 的探索步骤接手（不抛异常，且不会是候选）
    menu = [m for m in interp.menu(BOAT, idx, s) if m.action in only_leaving]
    p.bind(BOAT, idx, None, PLUGIN)
    assert p.choose(BOAT, idx, s, menu, Random(0), RunContext()) in only_leaving


def test_informed_shares_stay_in_place_with_greedy() -> None:
    idx, s = state_at(BOAT, "SC_archive", ("KN_ledger_names",))
    for tried in (set(), {"AC_archive__find_receipt"}, set(STAY_POOL)):
        for seed in range(4):
            assert choose(InformedPolicy(), BOAT, idx, s, seed, tried) == choose(
                GreedyExplorerPolicy(), BOAT, idx, s, seed, tried
            )


class _ScriptedOracle:
    """检定按脚本依次给出结果；代价与态度恒为 0。"""

    def __init__(self, outcomes: list[Outcome]) -> None:
        self._outcomes = list(outcomes)

    def applied(self) -> tuple[()]:
        return ()

    def numeric_state(self) -> tuple[()]:
        return ()

    def check(self, q: Any) -> Outcome:
        return self._outcomes.pop(0)

    def cost(self, q: Any) -> int:
        return 0

    def disposition(self, q: Any) -> int:
        return 0


@pytest.mark.parametrize("cls", [GreedyExplorerPolicy, InformedPolicy])
def test_retry_failed_check_then_answer(cls: type[GreedyExplorerPolicy]) -> None:
    sc = BOAT
    idx, s = state_at(sc, "SC_archive", ("KN_ledger_names",))
    pol = cls()
    pol.bind(sc, idx, None, PLUGIN)
    oracle = _ScriptedOracle([Outcome.failure, Outcome.success])
    # 先试过 find_receipt / read_ledger；第 1 回合 hire_boat 是 S 中唯一未试者
    ctx = RunContext(tried={"AC_archive__find_receipt", "AC_archive__read_ledger"})
    # 第 2 回合是随机档（第 1 回合不耗随机数）：取一个让随机档选中 hire_boat 的种子
    seed = next(i for i in range(99) if Random(i).choice(STAY_POOL) == "AC_archive__hire_boat")
    rng = Random(seed)
    seq: list[str] = []
    for _ in range(3):
        a = pol.choose(sc, idx, s, interp.menu(sc, idx, s), rng, ctx)
        ctx.tried.add(a)
        seq.append(a)
        s = interp.step(sc, idx, s, a, oracle).state
    assert seq[0] == seq[1] == "AC_archive__hire_boat"  # 失败后留在原场景重试，而非 back
    assert "AC_archive__back" not in seq
    assert seq[2] in LEDGER_CANDS  # FL_boat 置位后作答


@pytest.mark.parametrize("cls", [GreedyExplorerPolicy, InformedPolicy])
def test_seek_interrupt_choice(cls: type[GreedyExplorerPolicy]) -> None:
    sc = build(lambda d: scene_dict(d, "SC_archive").update(kind="interrupt"))
    assert "SC_archive" not in build_static(sc).dist_to
    idx, s = state_at(sc, "SC_platform", ("KN_ledger_names",))
    assert choose(cls(), sc, idx, s) == "AC_platform__count_shoes"
    idx, s = state_at(sc, "SC_archive", ("KN_ledger_names",))
    assert choose(cls(), sc, idx, s) in LEDGER_CANDS


def test_informed_override_always_consumes_same_blind_draw_as_greedy() -> None:
    sc, idx, s = at("SC_archive", ("KN_ledger_names",))
    informed = InformedPolicy()
    informed.bind(sc, idx, None, PLUGIN)
    greedy_policy = GreedyExplorerPolicy()
    seed = derive_seed(99, "informed", 0, "p")
    first, second = Random(seed), Random(seed)
    different = False
    for _ in range(8):
        blind = greedy_policy.pick_candidate(sc, idx, s, LEDGER_CANDS, first)
        actual = informed.pick_candidate(sc, idx, s, LEDGER_CANDS, second)
        assert actual == "AC_archive__shrine_ledger"
        assert first.getstate() == second.getstate()
        different |= blind != actual
    assert different


def test_due_and_seek_are_local_to_current_act() -> None:
    d = SC.model_dump(mode="json")
    act = copy.deepcopy(d["structure"]["acts"][0])
    act.update(
        id="AT_next", order=1, entry_scenes=["SC_archive"], time={"ticks": 2, "steps_per_tick": 3}
    )
    d["structure"]["acts"].append(act)
    scene_dict(d, "SC_archive")["act"] = "AT_next"
    sc = Scenario.model_validate(d)
    st = build_static(sc)
    # 即使绕过静态校验保留了跨幕 move_to，导航图也不能跨幕。
    assert "SC_archive" not in st.graph["SC_platform"]
    assert "SC_platform" not in st.dist_to["SC_archive"]
    p = GreedyExplorerPolicy()
    idx, s = state_at(sc, "SC_platform", ("KN_ledger_names",))
    assert p.due(sc, idx, s, st) is None
    assert p.seek(sc, idx, s, ["AC_platform__to_archive"], Random(0), st, set()) is None
    _, s = state_at(sc, "SC_platform", step=6)
    assert p.due(sc, idx, s, st) == 1
    _, s = state_at(sc, "SC_archive", step=2)
    assert p.due(sc, idx, s, st) is None
    _, s = state_at(sc, "SC_archive", step=3)
    assert p.due(sc, idx, s, st) == 0


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "move_to", "scene": "SC_archive"},
        {"type": "enter_interrupt", "scene": "SC_whisper"},
        {"type": "exit_interrupt"},
        {"type": "advance_act", "act": "AT_next", "entry": "SC_well"},
        {"type": "end_scenario", "ending": "ED_survive_dawn"},
    ],
)
def test_stay_excludes_even_one_leaving_outcome(effect: dict[str, str]) -> None:
    d = BOAT.model_dump(mode="json")
    hire = next(
        a for a in scene_dict(d, "SC_archive")["actions"] if a["id"] == "AC_archive__hire_boat"
    )
    hire["outcomes"][-1][1]["effects"] = [effect]
    sc = Scenario.model_validate(d)
    idx, s = state_at(sc, "SC_archive", ("KN_ledger_names",))
    st = build_static(sc)
    assert GreedyExplorerPolicy().seek(sc, idx, s, [hire["id"]], Random(0), st, set()) is None


def test_speedrunner_ignores_faults_and_uses_menu_order_independent_of_edge_order() -> None:
    a, b = "AC_platform__read_board", "AC_platform__count_shoes"
    fault = Edge(a, None, (), None, (), None, False, None, codes.F_ACT_SCOPE)
    assert _speed([_edge(b, T1), _edge(a, T2), fault], {T1: 1, T2: 1}, {}) == a
    assert _speed([fault, _edge(b, T1)], {T1: 2}, {}) == b
    assert _speed([fault, _edge(b, T1)], {}, {}) == a


def _evac_graph() -> tuple[Scenario, ScenarioIndex, State, Analysis, dict[LogicalKey, int]]:
    """第一步有故障分支、非撤离分支、最坏耗时差异和两条同成本路线。"""
    d = SC.model_dump(mode="json")
    platform = scene_dict(d, "SC_platform")
    platform["actions"][-1]["time_cost"] = 3
    d["endings"].append(d["endings"][1] | {"id": "ED_secret", "type": "hidden"})
    sc = Scenario.model_validate(d)
    idx, s = state_at(sc, "SC_platform")
    key = logical_key(s)
    menu = interp.menu(sc, idx, s)
    a, b, c, disabled, first, second, long = [m.action for m in menu]
    assert not menu[3].enabled
    slow = logical_key(replace(s, step=1))
    fast = logical_key(replace(s, step=2))
    safe = logical_key(replace(s, step=4, ended="ED_survive_dawn"))
    true = logical_key(replace(s, step=1, ended="ED_true_name"))
    hidden = logical_key(replace(s, step=1, ended="ED_secret"))
    edges = {
        key: [
            _edge(a, true),
            _edge(a, safe),
            Edge(b, None, (), None, (), None, False, None, codes.F_ACT_SCOPE),
            _edge(b, safe),
            _edge(c, safe),
            _edge(c, slow),
            _edge(disabled, safe),
            _edge(second, fast),
            _edge(first, fast),
            _edge(long, hidden),
        ],
        slow: [_edge(long, safe)],
        fast: [_edge(a, safe)],
        true: [],
        hidden: [],
        safe: [],
    }
    an = Mock(spec=Analysis)
    an.keys.side_effect = lambda: iter(edges)
    an.state.side_effect = lambda k: replace(s, step=k[2], ended=k[11])
    an.edges.side_effect = edges.__getitem__
    an.menu.side_effect = lambda k: menu if edges[k] else []
    an.dist_true.side_effect = {true: 0}.get
    an.dist_safe.side_effect = {true: 0, safe: 0, hidden: 0}.get
    return sc, idx, s, an, {key: 2, slow: 3, fast: 1, safe: 0}


def test_evacuate_minimizes_worst_case_and_reuses_bound_graph() -> None:
    sc, idx, s, an, expected = _evac_graph()
    assert evacuation(sc, an) == expected
    pol = EvacuatePolicy()
    pol.bind(sc, idx, an, PLUGIN)
    assert pol.w == expected
    before = pol.w
    pol.bind(sc, idx, an, PLUGIN)
    assert pol.w is before
    assert (
        pol.choose(sc, idx, s, interp.menu(sc, idx, s), Random(0), RunContext())
        == "AC_platform__to_archive"
    )
    assert pol.fallback_count == 0
    _, _, _, other, _ = _evac_graph()
    pol.bind(sc, idx, other, PLUGIN)
    assert pol.w is not before and pol.w == expected


def test_evacuate_falls_back_for_each_choice_outside_ev() -> None:
    sc, idx, s, an, _ = _evac_graph()
    # 只保留可通往真结局的混合分支，另一个候选的唯一分支为故障。
    key = logical_key(s)
    root_edges = an.edges(key)[:3]
    an.edges.side_effect = lambda k: root_edges if k == key else ()
    pol = EvacuatePolicy()
    pol.bind(sc, idx, an, PLUGIN)
    assert key not in pol.w
    for count in (1, 2):
        assert (
            pol.choose(sc, idx, s, interp.menu(sc, idx, s), Random(0), RunContext())
            == "AC_platform__read_board"
        )
        assert pol.fallback_count == count
    pol.bind(sc, idx, an, PLUGIN)
    assert pol.fallback_count == 0


def test_evacuate_requires_analysis() -> None:
    sc, idx, s = at("SC_platform")
    pol = EvacuatePolicy()
    with pytest.raises(RuntimeError):
        pol.choose(sc, idx, s, interp.menu(sc, idx, s), Random(0), RunContext())
    with pytest.raises(RuntimeError):
        pol.bind(sc, idx, None, PLUGIN)
