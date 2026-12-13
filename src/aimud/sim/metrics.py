"""M3 负责的 6 个依赖模拟的指标与阈值判定（C0 第 13.2 节）。"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Mapping, Sequence

from aimud.contracts.config import MetricsConfig
from aimud.contracts.enums import EndingType, EventKind, Severity
from aimud.contracts.issues import E_METRIC_MISSING, E_METRIC_UNKNOWN, Issue, Report, metric_code
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import RunRecord
from aimud.contracts.state import ScenarioIndex
from aimud.validator.metrics import M2_METRICS

SIM_METRICS: tuple[str, ...] = (
    "option_density",
    "info_drought_p90",
    "knowledge_gap",
    "informed_true_rate",
    "ending_diversity",
    "route_diversity",
)

GREEDY = "greedy"
INFORMED = "informed"


def p90_nearest_rank(values: Sequence[float]) -> float:
    """p90，最近秩法：排序后取下标 ``ceil(0.9 * n) - 1``。"""
    s = sorted(values)
    return s[math.ceil(0.9 * len(s)) - 1]


def longest_false_run(flags: Sequence[bool]) -> int:
    """连续 False 的最长段长度（局末未结束的段也计入）。"""
    best = cur = 0
    for f in flags:
        cur = 0 if f else cur + 1
        best = max(best, cur)
    return best


def event_kind_map(sc: Scenario) -> dict[str, EventKind]:
    """事件 id -> 类型（事件只声明在 ``sc.events``）。"""
    return {e.id: e.kind for e in sc.events}


def new_info_flags(sc: Scenario, record: RunRecord) -> list[bool]:
    """每回合是否有新信息（C0 13.2）：新知识、首次进入的场景、conditional / tier_cross 事件。"""
    kinds = event_kind_map(sc)
    visited = {sc.structure.start_scene}
    flags: list[bool] = []
    for t, lg in enumerate(record.logs):
        new_scene = lg.entered_new_scene and lg.scene_after not in visited
        visited.add(lg.scene_after)
        ev = any(
            kinds.get(e) in (EventKind.conditional, EventKind.tier_cross) for e in lg.events_fired
        )
        flags.append(record.new_knowledge[t] or new_scene or ev)
    return flags


def edit_distance[T](a: Sequence[T], b: Sequence[T]) -> int:
    """Levenshtein 编辑距离（插入 / 删除 / 替换各计 1）。"""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def route_sequence(sc: Scenario, record: RunRecord) -> tuple[str, ...]:
    """一局的场景序列：起始场景 + 每次进入新场景后的场景。"""
    return (
        sc.structure.start_scene,
        *(lg.scene_after for lg in record.logs if lg.entered_new_scene),
    )


def mean_pairwise_edit_distance(seqs: Sequence[Sequence[str]]) -> float | None:
    """各局序列两两（i<j）编辑距离的均值；相同序列去重并按计数加权。局数 < 2 返回 None。"""
    n = len(seqs)
    if n < 2:
        return None
    counts = Counter(tuple(s) for s in seqs)
    uniq = list(counts)
    total = 0
    for i, u in enumerate(uniq):
        for v in uniq[i + 1 :]:  # 相同序列之间距离为 0，不必累加
            total += counts[u] * counts[v] * edit_distance(u, v)
    return total / (n * (n - 1) / 2)


def true_end_rate(sc: Scenario, records: Sequence[RunRecord]) -> float | None:
    """真结局率；无局返回 None。"""
    if not records:
        return None
    true_ids = {e.id for e in sc.endings if e.type == EndingType.true_end}
    return sum(1 for r in records if r.ending in true_ids) / len(records)


def sim_stats(sc: Scenario, records: Mapping[str, list[RunRecord]]) -> list[tuple[str, float]]:
    """按 ``SIM_METRICS`` 顺序返回有值的指标。"""
    out: list[tuple[str, float]] = []
    greedy = records.get(GREEDY) or []
    informed = records.get(INFORMED) or []
    if greedy and informed:
        counts = [c for r in (*greedy, *informed) for c in r.option_counts]
        if counts:
            out.append(("option_density", float(statistics.median(counts))))
    if greedy:
        out.append(
            (
                "info_drought_p90",
                float(p90_nearest_rank([longest_false_run(new_info_flags(sc, r)) for r in greedy])),
            )
        )
    g_rate = true_end_rate(sc, greedy)
    i_rate = true_end_rate(sc, informed)
    if g_rate is not None and i_rate is not None:
        out.append(("knowledge_gap", i_rate - g_rate))
    if i_rate is not None:
        out.append(("informed_true_rate", i_rate))
    endings = {r.ending for rs in records.values() for r in rs if r.ending is not None}
    if any(records.values()):
        out.append(("ending_diversity", float(len(endings))))
    if greedy:
        rd = mean_pairwise_edit_distance([route_sequence(sc, r) for r in greedy])
        if rd is not None:
            out.append(("route_diversity", rd))
    return out


def coverage_issues(report: Report, metrics: MetricsConfig) -> list[Issue]:
    """合并后核对指标。契约 1.0 预留的 mid_divergence 尚无统计值。"""
    known = {*M2_METRICS, *SIM_METRICS, "mid_divergence"}
    values = dict(report.stats)
    errors = {i.code for i in report.issues if i.severity == Severity.error}
    issues: list[Issue] = []
    for th in metrics.thresholds:
        name = th.name
        if name not in known:
            issues.append(
                Issue(
                    code=E_METRIC_UNKNOWN,
                    severity=Severity.error,
                    message=f"未知指标 {name}",
                    refs=[name],
                    layer="LOAD",
                )
            )
        elif th.kind == "hard" and name not in values and metric_code(name, True) not in errors:
            issues.append(
                Issue(
                    code=E_METRIC_MISSING,
                    severity=Severity.error,
                    message=f"硬指标 {name} 缺少统计值",
                    refs=[name],
                    layer="V4",
                )
            )
    return issues


def sim_metrics(
    sc: Scenario,
    idx: ScenarioIndex,
    records: Mapping[str, list[RunRecord]],
    metrics: MetricsConfig,
) -> tuple[list[Issue], list[tuple[str, float]]]:
    """计算依赖模拟的指标（C0 13.2），返回 (阈值问题, 统计值)。"""
    stats = sim_stats(sc, records)
    vals = dict(stats)
    issues: list[Issue] = []
    for th in metrics.thresholds:
        name = th.name
        if name not in SIM_METRICS or name not in vals:
            continue
        v = vals[name]
        if not ((th.min is not None and v < th.min) or (th.max is not None and v > th.max)):
            continue
        hard = th.kind == "hard"
        issues.append(
            Issue(
                code=metric_code(name, hard),
                severity=Severity.error if hard else Severity.warning,
                message=f"指标 {name} = {v:g}，要求 min={th.min}、max={th.max}",
                refs=[name],
                layer="V4",
            )
        )
    return issues, stats
