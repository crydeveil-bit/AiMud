"""sim_metrics 各口径的手算用例（C0 13.2）。"""

from __future__ import annotations

import itertools
from dataclasses import replace
from decimal import Decimal
from typing import Literal

import pytest
from sim_helpers import F1_METRICS, build

from aimud.contracts.config import MetricsConfig, MetricThreshold, release_metrics_config
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Difficulty, Outcome, ScaleTier, Severity
from aimud.contracts.interpreter_api import SimMetricsFn, StepLog
from aimud.contracts.issues import Issue, Report, metric_code
from aimud.contracts.meta import DEFAULT_META_CONFIG, RULES_VERSION
from aimud.contracts.oracle import BASELINE_PROFILE
from aimud.contracts.scenario import EntryHook, Scenario
from aimud.contracts.simulation import RunRecord
from aimud.contracts.state import build_index
from aimud.sim.metrics import (
    edit_distance,
    evaluate_metrics,
    longest_false_run,
    mean_pairwise_edit_distance,
    new_info_flags,
    p90_nearest_rank,
    route_sequence,
    sim_metrics,
)

SC = build()
IDX = build_index(SC)
TRUE = "ED_true_name"
FAIL = "ED_fail_drowned"
SURV = "ED_survive_dawn"
START = SC.structure.start_scene
C0 = EntryContext()
KEYS = ("KN_ledger_names",)
type Matrix = dict[tuple[str, EntryContext, str], list[RunRecord]]


def _log(scene_after: str, entered: bool, events: list[str] | None = None) -> StepLog:
    return StepLog(
        action="AC_platform__read_board",
        outcome=Outcome.success,
        trace=(),
        tier_crossings=[],
        ticks_crossed=[],
        events_fired=list(events or []),
        scene_before=START,
        scene_after=scene_after,
        entered_new_scene=entered,
        ended=None,
        rendered=[],
        action_changed=False,
        knowledge_before_action=0,
        knowledge_after_action=0,
        event_knowledge_before=[],
        event_knowledge_after=[],
        act_advanced=None,
        terminated_by=None,
        knowledge_granted=[],
        action_granted=[],
        modifiers_applied=[],
    )


def rec(
    policy: str = "greedy",
    ending: str | None = None,
    counts: list[int] | None = None,
    nk: list[bool] | None = None,
    scenes: list[tuple[str, bool]] | None = None,
    events: list[list[str]] | None = None,
    *,
    chars: list[int] | None = None,
    credited: bool = False,
    guaranteed: bool = False,
    entry: EntryContext = C0,
) -> RunRecord:
    if scenes is None:
        scenes = [(START, False)] * len(nk or counts or chars or [])
    logs = [_log(s, e, events[t] if events else None) for t, (s, e) in enumerate(scenes)]
    knowledge = frozenset(KEYS) if credited else frozenset()
    return RunRecord(
        policy=policy,
        run_index=0,
        seed=0,
        logs=logs,
        option_counts=counts or [3] * len(logs),
        new_knowledge=nk if nk is not None else [False] * len(logs),
        ending=ending,
        profile=BASELINE_PROFILE,
        entry_context=entry,
        scoring_knowledge=knowledge,
        final_seen_knowledge=knowledge,
        final_export_bank=(),
        turn_chars=chars or [1] * len(logs),
        guaranteed_at_entry=guaranteed,
        fallback_count=0,
    )


def cfg(*ths: MetricThreshold) -> MetricsConfig:
    return MetricsConfig(tier=ScaleTier.small, thresholds=ths, technical=True)


def th(
    name: str,
    kind: Literal["hard", "soft"] = "hard",
    lo: float | str | None = None,
    hi: float | None = None,
) -> MetricThreshold:
    return MetricThreshold(
        name=name,
        kind=kind,
        min=Decimal(str(lo)) if lo is not None else None,
        max=Decimal(str(hi)) if hi is not None else None,
    )


def matrix(records: dict[str, list[RunRecord]]) -> Matrix:
    return {("baseline", C0, policy): runs for policy, runs in records.items()}


def evaluate(
    groups: Matrix,
    metrics: MetricsConfig = F1_METRICS,
    *,
    full_text: bool = True,
    sc: Scenario = SC,
) -> Report:
    return evaluate_metrics(
        sc,
        build_index(sc),
        groups,
        metrics,
        config=DEFAULT_META_CONFIG,
        key_knowledge_ids=KEYS,
        full_text=full_text,
    )


def baseline_metrics(
    records: dict[str, list[RunRecord]],
    metrics: MetricsConfig,
) -> tuple[list[Issue], list[tuple[str, float]]]:
    compute: SimMetricsFn = sim_metrics
    issues, values = compute(
        SC, IDX, matrix(records), metrics, config=DEFAULT_META_CONFIG, key_knowledge_ids=KEYS
    )
    return issues, [(name, value) for name, value in values if not name.startswith("sim.")]


def stats(records: dict[str, list[RunRecord]]) -> dict[str, float]:
    return dict(baseline_metrics(records, cfg())[1])


# ---------------------------------------------------------------- 纯函数


def test_p90_n10_and_n7() -> None:
    assert p90_nearest_rank(list(range(10, 0, -1))) == 9  # ceil(9)=9 -> 下标 8 -> 值 9
    assert p90_nearest_rank([1, 2, 3, 4, 5, 6, 7]) == 7  # ceil(6.3)=7 -> 下标 6
    assert p90_nearest_rank([4]) == 4


def test_longest_false_run_unfinished_tail() -> None:
    assert longest_false_run([True, False, False, True, False]) == 2
    assert longest_false_run([True, False, True, False, False, False]) == 3  # 局末未结束
    assert longest_false_run([]) == 0
    assert longest_false_run([True, True]) == 0


def test_edit_distance_ops() -> None:
    assert edit_distance("abc", "abc") == 0
    assert edit_distance("abc", "abxc") == 1  # 插入
    assert edit_distance("abc", "ac") == 1  # 删除
    assert edit_distance("abc", "abd") == 1  # 替换
    assert edit_distance("kitten", "sitting") == 3
    assert edit_distance([], ["a", "b"]) == 2


def test_route_sequence_only_new_scenes() -> None:
    r = rec(scenes=[("SC_a", False), ("SC_b", True), ("SC_b", False), ("SC_a", True)])
    assert route_sequence(SC, r) == (SC.structure.start_scene, "SC_b", "SC_a")


def test_weighted_mean_equals_naive_pairwise() -> None:
    seqs = [("a", "b"), ("a", "b"), ("a", "c", "b"), ("x",), ("a", "b"), ("x",)]
    naive = [edit_distance(p, q) for p, q in itertools.combinations(seqs, 2)]
    got = mean_pairwise_edit_distance(seqs)
    assert got is not None
    assert got == pytest.approx(sum(naive) / len(naive))


def test_pairwise_hand_calc_and_too_few() -> None:
    assert mean_pairwise_edit_distance([("a",), ("b",), ("b",)]) == pytest.approx(2 / 3)
    assert mean_pairwise_edit_distance([("a",)]) is None
    assert mean_pairwise_edit_distance([]) is None
    assert mean_pairwise_edit_distance([("a",), ("a",)]) == 0.0


# ---------------------------------------------------------------- new_info_flags


def test_flags_first_entry_counts() -> None:
    r = rec(scenes=[("SC_archive", True), (START, False)])
    assert new_info_flags(SC, r) == [True, False]


def test_flags_revisit_does_not_count() -> None:
    r = rec(scenes=[("SC_archive", True), ("SC_well", True), ("SC_archive", True)])
    assert new_info_flags(SC, r) == [True, True, False]


def test_flags_tick_event_does_not_count() -> None:
    r = rec(scenes=[(START, False)] * 2, events=[["EV_tick_fog"], ["EV_tick_wind", "EV_tick_fog"]])
    assert new_info_flags(SC, r) == [False, False]


def test_flags_tier_cross_event_counts() -> None:
    r = rec(scenes=[(START, False)] * 2, events=[["EV_dread_peak"], []])
    assert new_info_flags(SC, r) == [True, False]


def test_flags_conditional_event_counts() -> None:
    r = rec(scenes=[(START, False)] * 2, events=[["EV_tick_fog", "EV_smoke"], []])
    assert new_info_flags(SC, r) == [True, False]


def test_flags_interrupt_scene_first_entry_counts() -> None:
    r = rec(scenes=[("SC_whisper", True), ("SC_archive", True), ("SC_whisper", True)])
    assert new_info_flags(SC, r) == [True, True, False]


def test_flags_start_scene_previsited() -> None:
    r = rec(scenes=[("SC_archive", True), (START, True)])
    assert new_info_flags(SC, r) == [True, False]


def test_flags_new_knowledge_counts() -> None:
    r = rec(nk=[False, True, False])
    assert new_info_flags(SC, r) == [False, True, False]


def test_drought_end_to_end_mixed() -> None:
    # 局 A：回合 = 新场景(T) / 重访(F) / tick(F) / tier_cross(T) / F / F / F（局末）-> 最长 3
    a = rec(
        scenes=[("SC_archive", True), ("SC_archive", True), (START, False), (START, False)]
        + [(START, False)] * 3,
        events=[[], [], ["EV_tick_wind"], ["EV_dread_peak"], [], [], []],
    )
    # 局 B：start 回访(F) / 新知识(T) / 新场景(T) / conditional(T) / F -> 最长 1
    b = rec(
        nk=[False, True, False, False, False],
        scenes=[(START, True), (START, False), ("SC_well", True), (START, False), (START, False)],
        events=[[], [], [], ["EV_smoke"], []],
    )
    # n=2：ceil(1.8)-1 = 1 -> 排序后的第二个值
    assert stats({"greedy": [a, b]})["info_drought_p90"] == 3.0
    assert stats({"greedy": [b]})["info_drought_p90"] == 1.0


# ---------------------------------------------------------------- 指标


def test_option_density_median_even_count_mean() -> None:
    s = stats({"greedy": [rec(counts=[3, 4])], "informed": [rec("informed", counts=[7, 9])]})
    assert s["option_density"] == 5.5  # 合并 [3,4,7,9] 取中位 (4+7)/2


def test_option_density_ignores_other_policies() -> None:
    s = stats(
        {
            "greedy": [rec(counts=[2])],
            "informed": [rec("informed", counts=[4])],
            "random": [rec("random", counts=[100, 100, 100])],
        }
    )
    assert s["option_density"] == 3.0


def test_info_drought_p90_over_runs() -> None:
    # 每局最长干旱：局1 = 2，局2 = 3（局末未结束），其余 = 0
    runs = [rec(nk=[True, False, False, True]), rec(nk=[True, False, False, False])]
    runs += [rec(nk=[True]) for _ in range(8)]
    s = stats({"greedy": runs})
    assert s["info_drought_p90"] == 2.0  # n=10 -> 排序下标 8 -> 值 2（3 在下标 9）


def test_true_rate_and_gap() -> None:
    greedy = [rec(ending=TRUE), rec(ending=FAIL), rec(ending=FAIL), rec(ending=None)]
    informed = [rec("informed", ending=TRUE)] * 3 + [rec("informed", ending=SURV)]
    s = stats({"greedy": greedy, "informed": informed})
    assert s["informed_true_rate"] == 0.75
    assert s["knowledge_gap"] == pytest.approx(0.75 - 0.25)


def test_ending_diversity_all_policies_none_excluded() -> None:
    s = stats(
        {
            "greedy": [rec(ending=TRUE), rec(ending=None)],
            "random": [rec("random", ending=FAIL)] * 2,
            "speedrunner": [rec("speedrunner", ending=TRUE), rec("speedrunner", ending=SURV)],
        }
    )
    assert s["ending_diversity"] == 3.0


def test_route_diversity_from_greedy_logs() -> None:
    a = rec(scenes=[("SC_x", True)])
    b = rec(scenes=[("SC_x", True), ("SC_y", True)])
    c = rec(scenes=[("SC_x", False)])
    s = stats({"greedy": [a, b, c]})
    # 序列: [s,x] [s,x,y] [s]；距离 1,1,2 -> 4/3
    assert s["route_diversity"] == pytest.approx(4 / 3)


def test_missing_policies_no_value_no_issue() -> None:
    conf = cfg(
        th("option_density", lo=3, hi=7),
        th("knowledge_gap", lo=0.4),
        th("informed_true_rate", lo=0.5),
        th("info_drought_p90", hi=5),
        th("route_diversity", "soft", lo=1),
    )
    issues, st = baseline_metrics({"random": [rec("random", ending=TRUE)]}, conf)
    assert issues == []
    assert [n for n, _ in st] == ["ending_diversity"]
    issues, st = baseline_metrics({"greedy": [], "informed": []}, conf)
    assert issues == [] and st == []
    # 仅 informed：有 informed_true_rate，无 knowledge_gap / option_density
    _, st = baseline_metrics({"informed": [rec("informed", ending=TRUE)]}, conf)
    assert [n for n, _ in st] == ["informed_true_rate", "ending_diversity"]
    # 单局 greedy：route_diversity 不出值
    _, st = baseline_metrics({"greedy": [rec()]}, conf)
    assert "route_diversity" not in dict(st)


def test_stats_order() -> None:
    g = [rec(ending=TRUE, counts=[3], nk=[False], scenes=[("SC_x", True)]), rec(ending=FAIL)]
    i = [rec("informed", ending=TRUE, counts=[4])] * 2
    _, st = baseline_metrics({"greedy": g, "informed": i}, cfg())
    assert [n for n, _ in st] == [
        "option_density",
        "info_drought_p90",
        "knowledge_gap",
        "informed_true_rate",
        "ending_diversity",
        "route_diversity",
        "turn_chars_p95",
    ]
    assert all(isinstance(v, float) for _, v in st)


# ---------------------------------------------------------------- 阈值


def test_pending_threshold_no_issue() -> None:
    a, b = rec(scenes=[("SC_x", True)]), rec()
    issues, st = baseline_metrics({"greedy": [a, b]}, cfg(th("route_diversity", "soft")))
    assert issues == [] and "route_diversity" in dict(st)


def test_hard_and_soft_codes_and_severity() -> None:
    recs = {"greedy": [rec(ending=FAIL, counts=[1])], "informed": [rec("informed", counts=[1])]}
    conf = cfg(
        th("option_density", "hard", 3, 7),
        th("ending_diversity", "soft", lo=3),
        th("informed_true_rate", "hard", lo=0.5),
    )
    issues, _ = baseline_metrics(recs, conf)
    by = {i.code: i for i in issues}
    assert set(by) == {
        metric_code("option_density", True),
        metric_code("ending_diversity", False),
        metric_code("informed_true_rate", True),
    }
    assert by[metric_code("option_density", True)].severity == Severity.error
    assert by[metric_code("ending_diversity", False)].severity == Severity.warning
    assert by[metric_code("option_density", True)].layer == "V4"
    assert by[metric_code("option_density", True)].refs == ["option_density"]
    assert "option_density = 1" in by[metric_code("option_density", True)].message


def test_in_range_and_boundary_no_issue_and_foreign_names_ignored() -> None:
    recs = {"greedy": [rec(counts=[3])], "informed": [rec("informed", counts=[7])]}
    conf = cfg(th("option_density", "hard", 3, 7), th("meaningful_ratio", "hard", lo=0.99))
    issues, st = baseline_metrics(recs, conf)
    assert issues == []  # 中位数 5；M2 的指标名被忽略
    assert dict(st)["option_density"] == 5.0


def test_max_violation() -> None:
    runs = [rec(nk=[False] * 6)]
    issues, _ = baseline_metrics({"greedy": runs}, cfg(th("info_drought_p90", hi=5)))
    assert [i.code for i in issues] == [metric_code("info_drought_p90", True)]


# ---------------------------------------------------------------- C0-v2 §12


def _trials(policy: str, wins: int, size: int = 500) -> list[RunRecord]:
    return [rec(policy, TRUE)] * wins + [rec(policy, FAIL)] * (size - wins)


@pytest.mark.parametrize("delta", [-1, 0, 1])
@pytest.mark.parametrize(
    ("name", "role", "difficulty", "target"),
    [
        ("knowledge_gap", "baseline", Difficulty.D1, 200),
        ("weak_informed_true_rate", "weak", Difficulty.D1, 150),
        ("strong_knowledge_gap", "strong", Difficulty.D1, 125),
        ("informed_true_rate", "baseline", Difficulty.D1, 350),
        ("informed_true_rate", "baseline", Difficulty.D2, 300),
        ("informed_true_rate", "baseline", Difficulty.D3, 250),
        ("informed_true_rate", "baseline", Difficulty.D4, 200),
    ],
)
def test_hard_ratios_exact_at_bound_and_one_win_either_side(
    name: str,
    role: str,
    difficulty: Difficulty,
    target: int,
    delta: int,
) -> None:
    # gap 选择 350/500 - 150/500 = 0.4。二进制浮点减法会在恰等时误拒。
    metrics = release_metrics_config(ScaleTier.small, difficulty, RULES_VERSION)
    greedy = 150 if name.endswith("_gap") else 0
    groups = {
        (role, C0, "greedy"): _trials("greedy", greedy),
        (role, C0, "informed"): _trials("informed", greedy + target + delta),
    }
    report = evaluate(groups, metrics)
    assert dict(report.stats)[name] == (target + delta) / 500
    assert any(i.code == metric_code(name, True) for i in report.issues) == (delta < 0)


def test_display_rounding_never_influences_threshold_comparison() -> None:
    groups = matrix({"informed": _trials("informed", 1, 10)})
    name = "informed_true_rate"
    report = evaluate(groups, cfg(th(name, lo="0.10000000000000000001")))
    assert dict(report.stats)[name] == 0.1
    assert [issue.code for issue in report.issues] == [metric_code(name, True)]


@pytest.mark.parametrize("other", ["informed", "evacuate"])
def test_unequal_trials_rejected_before_averaging(other: str) -> None:
    groups = matrix({"greedy": [rec()], other: [rec(other)] * 2})
    with pytest.raises(ValueError, match="矩阵不完整"):
        evaluate(groups)


def test_paired_roles_distinct_keys_and_diversity_scope() -> None:
    witness = EntryContext(hooks=frozenset({"HK_lamp"}))
    hook = EntryHook.model_validate(
        {
            "id": "HK_lamp",
            "requires_tag": "TG_light",
            "grants_item": "IT_old_ticket",
            "consume_on_use": False,
        }
    )
    sc = SC.model_copy(
        update={"structure": SC.structure.model_copy(update={"entry_hooks": [hook]})}
    )
    groups: Matrix = {
        ("baseline", C0, "greedy"): [rec(ending=FAIL)],
        ("baseline", C0, "informed"): [rec("informed", FAIL)],
        ("baseline", C0, "evacuate"): [rec("evacuate", SURV)],
        ("strong", C0, "greedy"): [rec(ending=FAIL)],
        ("strong", C0, "informed"): [rec("informed", TRUE)],
        ("strong_hook", witness, "greedy"): [rec(ending=TRUE, entry=witness)],
        ("strong_hook", witness, "informed"): [rec("informed", FAIL, entry=witness)],
        ("weak", C0, "informed"): [rec("informed", TRUE)],
    }
    report = evaluate(groups, sc=sc)
    assert report == evaluate(dict(reversed(list(groups.items()))), sc=sc)
    values = dict(report.stats)
    assert len(values) == len(report.stats)
    assert values["knowledge_gap"] == 0
    assert values["strong_knowledge_gap"] == 1
    assert values["hook_knowledge_gap"] == -1
    assert values["weak_informed_true_rate"] == 1
    assert values["ending_diversity"] == 1
    assert values["sim.strong.c0.informed.true_rate"] == 1
    assert values["sim.strong_hook.HK_lamp.informed.true_rate"] == 0


def test_empty_soft_values_have_reasons() -> None:
    report = evaluate(matrix({"greedy": [rec()]}), full_text=False)
    missing = dict(report.stats_missing)
    assert missing["route_diversity"] == "样本不足"
    assert missing["hook_knowledge_gap"] == "不适用（无钩子）"
    assert missing["mid_divergence"]
    assert missing["turn_chars_p95"] == "未到阶段"
    assert not set(missing).intersection(dict(report.stats))


@pytest.mark.parametrize(("size", "answer"), [(20, 350), (21, 351)])
def test_p95_uses_integer_rank_and_baseline_greedy_only(size: int, answer: int) -> None:
    groups: Matrix = {
        ("baseline", C0, "greedy"): [rec(chars=[351] * (size - 19) + [350] * 19)],
        ("baseline", C0, "informed"): [rec("informed", chars=[999] * size)],
        ("weak", C0, "greedy"): [rec(chars=[999] * size)],
    }
    name = "turn_chars_p95"
    metrics = cfg(th(name, hi=350))
    report = evaluate(groups, metrics)
    assert dict(report.stats)[name] == answer
    assert bool(report.issues) == (answer > 350)
    before = evaluate(groups, metrics, full_text=False)
    assert not before.issues and name not in dict(before.stats)
    assert dict(before.stats_missing)[name] == "未到阶段"


def test_survive_floor_uses_first_rewards_and_scoring_knowledge() -> None:
    # F1 是 D1。知情型 80 + 0，撤离型 16 + 0；最后一局只有终局授予的知识。
    evacuate = rec("evacuate", SURV, guaranteed=True, credited=True)
    late = replace(evacuate, scoring_knowledge=frozenset())
    groups = matrix(
        {
            "informed": [rec("informed", TRUE, credited=True), rec("informed", FAIL)],
            "evacuate": [evacuate, late],
        }
    )
    values = dict(evaluate(groups).stats)
    assert values["survive_floor_ratio"] == 0.2
    assert values["sim.baseline.c0.evacuate.survive.repeat_points"] == 2
    assert values["sim.baseline.c0.informed.fail.repeat_points"] == 0


@pytest.mark.parametrize(("guaranteed", "reason"), [(False, "无保证撤离"), (True, "知情型零收益")])
def test_survive_floor_unavailable(guaranteed: bool, reason: str) -> None:
    groups = matrix(
        {
            "informed": [rec("informed", FAIL)],
            "evacuate": [rec("evacuate", SURV, guaranteed=guaranteed, credited=True)],
        }
    )
    report = evaluate(groups)
    assert "survive_floor_ratio" not in dict(report.stats)
    assert dict(report.stats_missing)["survive_floor_ratio"] == reason


def test_repeat_economy_reports_safe_hidden_and_zero_key_true_separately() -> None:
    raw = SC.model_dump(mode="json", by_alias=True)
    for source, target in ((TRUE, "ED_hidden_alive"), (FAIL, "ED_hidden_dead")):
        template = next(e for e in raw["endings"] if e["id"] == source)
        raw["endings"].append(
            {
                **template,
                "id": target,
                "type": "hidden",
                "meta": {**template["meta"], "reward_key": target},
            }
        )
    sc = Scenario.model_validate(raw)
    groups = matrix(
        {
            "greedy": [
                rec(ending=TRUE, counts=[2]),
                rec(ending=TRUE, counts=[3, 4], credited=True),
                rec(ending="ED_hidden_alive", counts=[3, 3], credited=True),
                rec(ending="ED_hidden_dead", counts=[2, 2, 2], credited=True),
            ]
        }
    )
    values = dict(evaluate(groups, sc=sc).stats)
    prefix = "sim.baseline.c0.greedy."
    assert values[prefix + "true_end.repeat_points"] == 10
    assert values[prefix + "true_end.zero_knowledge.repeat_points_per_run"] == 2
    assert values[prefix + "true_end.zero_knowledge.run.0.repeat_points"] == 2
    assert prefix + "true_end.zero_knowledge.run.1.repeat_points" not in values
    assert values[prefix + "hidden.repeat_points"] == 8
    assert values[prefix + "hidden.turns"] == 5
    assert values[prefix + "hidden.safe.repeat_points"] == 8
    assert values[prefix + "hidden.safe.turns"] == 2
    assert values[prefix + "hidden.safe.runs"] == 1


@pytest.mark.parametrize(("percentage", "reward"), [(10, 7), (30, 20)])
def test_configured_repeat_percentage_handles_exact_half_up(percentage: int, reward: int) -> None:
    # D2，两个关键知识获得一个，首通 65，重复收益 6.5 和 19.5 必须半数进位。
    config = DEFAULT_META_CONFIG.model_copy(update={"REPEAT_RATIO_PCT": percentage})
    sc = SC.model_copy(update={"meta": SC.meta.model_copy(update={"difficulty": Difficulty.D2})})
    groups = matrix({"greedy": [rec(ending=TRUE, credited=True)]})
    report = evaluate_metrics(
        sc,
        build_index(sc),
        groups,
        cfg(),
        config=config,
        key_knowledge_ids=(*KEYS, "KN_missing_count"),
    )
    assert dict(report.stats)["sim.baseline.c0.greedy.true_end.repeat_points"] == reward
