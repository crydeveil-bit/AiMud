"""sim_metrics 各口径的手算用例（C0 13.2）。"""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from aimud.contracts.config import MetricsConfig, MetricThreshold
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.interpreter_api import StepLog
from aimud.contracts.issues import Issue, Report
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import RunRecord
from aimud.contracts.state import build_index
from aimud.sim.metrics import (
    coverage_issues,
    edit_distance,
    longest_false_run,
    mean_pairwise_edit_distance,
    new_info_flags,
    p90_nearest_rank,
    route_sequence,
    sim_metrics,
)

ROOT = Path(__file__).resolve().parents[2]
SC = Scenario.model_validate(
    json.loads((ROOT / "fixtures/micro/scenario.json").read_text(encoding="utf-8"))
)
IDX = build_index(SC)
TRUE = "ED_true_name"
FAIL = "ED_fail_drowned"
SURV = "ED_survive_dawn"


def _log(scene_after: str, entered: bool, events: list[str] | None = None) -> StepLog:
    n: Any = None  # 本模块不读取的字段
    return StepLog(
        action=n, outcome=n, trace=n, tier_crossings=[], ticks_crossed=[],
        events_fired=list(events or []),
        scene_before=n, scene_after=scene_after, entered_new_scene=entered, ended=None,
        rendered=[], action_changed=False, knowledge_before_action=0, knowledge_after_action=0,
        event_knowledge_before=[], event_knowledge_after=[],
    )  # fmt: skip


START = SC.structure.start_scene


def rec(
    policy: str = "greedy",
    ending: str | None = None,
    counts: list[int] | None = None,
    nk: list[bool] | None = None,
    scenes: list[tuple[str, bool]] | None = None,
    events: list[list[str]] | None = None,
) -> RunRecord:
    """scenes 缺省时，按 nk 的长度生成停留在起始场景的回合；events 按回合给出。"""
    if scenes is None:
        scenes = [(START, False)] * len(nk or [])
    logs = [_log(s, e, events[t] if events else None) for t, (s, e) in enumerate(scenes)]
    return RunRecord(
        policy=policy, run_index=0, seed=0, logs=logs,
        option_counts=counts or [], new_knowledge=nk if nk is not None else [False] * len(logs),
        ending=ending,
    )  # fmt: skip


def cfg(*ths: MetricThreshold) -> MetricsConfig:
    return MetricsConfig(tier=ScaleTier.small, thresholds=list(ths))


def th(name: str, kind: str = "hard", lo: float | None = None, hi: float | None = None) -> Any:
    return MetricThreshold(name=name, kind=kind, min=lo, max=hi)  # type: ignore[arg-type]


def stats(records: dict[str, list[RunRecord]]) -> dict[str, float]:
    return dict(sim_metrics(SC, IDX, records, cfg())[1])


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
            "random": [rec("random", ending=FAIL)],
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
    issues, st = sim_metrics(SC, IDX, {"random": [rec("random", ending=TRUE)]}, conf)
    assert issues == []
    assert [n for n, _ in st] == ["ending_diversity"]
    issues, st = sim_metrics(SC, IDX, {"greedy": [], "informed": []}, conf)
    assert issues == [] and st == []
    # 仅 informed：有 informed_true_rate，无 knowledge_gap / option_density
    _, st = sim_metrics(SC, IDX, {"informed": [rec("informed", ending=TRUE)]}, conf)
    assert [n for n, _ in st] == ["informed_true_rate", "ending_diversity"]
    # 单局 greedy：route_diversity 不出值
    _, st = sim_metrics(SC, IDX, {"greedy": [rec()]}, conf)
    assert "route_diversity" not in dict(st)


def test_stats_order() -> None:
    g = [rec(ending=TRUE, counts=[3], nk=[False], scenes=[("SC_x", True)]), rec(ending=FAIL)]
    i = [rec("informed", ending=TRUE, counts=[4])]
    _, st = sim_metrics(SC, IDX, {"greedy": g, "informed": i}, cfg())
    assert [n for n, _ in st] == [
        "option_density",
        "info_drought_p90",
        "knowledge_gap",
        "informed_true_rate",
        "ending_diversity",
        "route_diversity",
    ]
    assert all(isinstance(v, float) for _, v in st)


# ---------------------------------------------------------------- 阈值


def test_pending_threshold_no_issue() -> None:
    a, b = rec(scenes=[("SC_x", True)]), rec()
    issues, st = sim_metrics(SC, IDX, {"greedy": [a, b]}, cfg(th("route_diversity", "soft")))
    assert issues == [] and "route_diversity" in dict(st)


def test_hard_and_soft_codes_and_severity() -> None:
    recs = {"greedy": [rec(ending=FAIL, counts=[1])], "informed": [rec("informed", counts=[1])]}
    conf = cfg(
        th("option_density", "hard", 3, 7),
        th("ending_diversity", "soft", lo=3),
        th("informed_true_rate", "hard", lo=0.5),
    )
    issues, _ = sim_metrics(SC, IDX, recs, conf)
    by = {i.code: i for i in issues}
    assert set(by) == {
        "E_METRIC_OPTION_DENSITY",
        "W_METRIC_ENDING_DIVERSITY",
        "E_METRIC_INFORMED_TRUE_RATE",
    }
    assert by["E_METRIC_OPTION_DENSITY"].severity == Severity.error
    assert by["W_METRIC_ENDING_DIVERSITY"].severity == Severity.warning
    assert by["E_METRIC_OPTION_DENSITY"].layer == "V4"
    assert by["E_METRIC_OPTION_DENSITY"].refs == ["option_density"]
    assert "option_density = 1" in by["E_METRIC_OPTION_DENSITY"].message


def test_in_range_and_boundary_no_issue_and_foreign_names_ignored() -> None:
    recs = {"greedy": [rec(counts=[3])], "informed": [rec("informed", counts=[7])]}
    conf = cfg(th("option_density", "hard", 3, 7), th("meaningful_ratio", "hard", lo=0.99))
    issues, st = sim_metrics(SC, IDX, recs, conf)
    assert issues == []  # 中位数 5；M2 的指标名被忽略
    assert dict(st)["option_density"] == 5.0


def test_max_violation() -> None:
    runs = [rec(nk=[False] * 6)]
    issues, _ = sim_metrics(SC, IDX, {"greedy": runs}, cfg(th("info_drought_p90", hi=5)))
    assert [i.code for i in issues] == ["E_METRIC_INFO_DROUGHT_P90"]


def test_missing_metric_skips_existing_error_and_soft_threshold() -> None:
    metrics = MetricsConfig(
        tier=ScaleTier.small,
        thresholds=[
            MetricThreshold(name="luck_dependency", kind="hard", max=1),
            MetricThreshold(name="route_diversity", kind="soft"),
        ],
    )
    issue = Issue(
        code="E_METRIC_LUCK_DEPENDENCY",
        severity=Severity.error,
        refs=["luck_dependency"],
        layer="V4",
        message="∞",
    )
    report = Report(scenario_id="test", issues=[issue], stats=[])
    assert coverage_issues(report, metrics) == []
    empty = Report(scenario_id="test", issues=[], stats=[])
    assert [i.refs for i in coverage_issues(empty, metrics)] == [["luck_dependency"]]
