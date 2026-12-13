"""模拟指标与经济观察（C0 §13.2、C0-v2 §7.3、§12）。"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from aimud.contracts.config import MetricsConfig
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import EndingType, EventKind, Severity, is_safe_outcome
from aimud.contracts.ids import KnowledgeId
from aimud.contracts.issues import Issue, Report, metric_code
from aimud.contracts.meta import MetaConfig, score
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import RunRecord
from aimud.contracts.state import ScenarioIndex

SIM_METRICS: tuple[str, ...] = (
    "option_density",
    "info_drought_p90",
    "knowledge_gap",
    "informed_true_rate",
    "ending_diversity",
    "route_diversity",
    "mid_divergence",
    "weak_informed_true_rate",
    "strong_knowledge_gap",
    "hook_knowledge_gap",
    "turn_chars_p95",
    "survive_floor_ratio",
)

_ORIGINAL = ("random", "greedy", "informed", "speedrunner")
type _Records = Mapping[tuple[str, EntryContext, str], list[RunRecord]]
type _Samples = dict[str, dict[str, list[RunRecord]]]


def _rank(values: Sequence[int], percentile: int) -> int:
    return sorted(values)[(percentile * len(values) + 99) // 100 - 1]


def p90_nearest_rank(values: Sequence[int]) -> int:
    return _rank(values, 90)


def longest_false_run(flags: Sequence[bool]) -> int:
    """连续 False 的最长段长度（局末未结束的段也计入）。"""
    best = cur = 0
    for f in flags:
        cur = 0 if f else cur + 1
        best = max(best, cur)
    return best


def new_info_flags(sc: Scenario, record: RunRecord) -> list[bool]:
    """每回合是否有新信息（含首次进入打断场景，排除 tick 事件）。"""
    informative = {
        e.id for e in sc.events if e.kind in (EventKind.conditional, EventKind.tier_cross)
    }
    visited = {sc.structure.start_scene}
    flags: list[bool] = []
    for lg, learned in zip(record.logs, record.new_knowledge, strict=True):
        new_scene = lg.entered_new_scene and lg.scene_after not in visited
        visited.add(lg.scene_after)
        flags.append(learned or new_scene or not informative.isdisjoint(lg.events_fired))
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


def mean_pairwise_edit_distance(seqs: Sequence[Sequence[str]]) -> Fraction | None:
    """各局序列两两（i<j）编辑距离的均值；相同序列去重并按计数加权。"""
    n = len(seqs)
    if n < 2:
        return None
    counts = Counter(tuple(s) for s in seqs)
    uniq = list(counts)
    total = 0
    for i, u in enumerate(uniq):
        for v in uniq[i + 1 :]:
            total += counts[u] * counts[v] * edit_distance(u, v)
    return Fraction(2 * total, n * (n - 1))


def _entry_name(ctx: EntryContext) -> str:
    name = "+".join(sorted(ctx.hooks)) or "c0"
    return name if ctx.erosion_band is None else f"{name}-band{ctx.erosion_band}"


def _samples(records: _Records) -> _Samples:
    """每个角色只有一个推导开局，带钩子的强角色单列 strong_hook。"""
    if len({len(runs) for runs in records.values()}) > 1:
        raise ValueError("矩阵不完整：不同组的局数不相等")
    samples: _Samples = defaultdict(dict)
    contexts: dict[str, EntryContext] = {}
    for (role, ctx, policy), runs in records.items():
        if contexts.setdefault(role, ctx) != ctx:
            raise ValueError(f"矩阵不完整：{role} 开局冲突")
        if runs:
            samples[role][policy] = runs
    return samples


@dataclass(slots=True)
class _Totals:
    runs: int = 0
    turns: int = 0
    repeat_points: int = 0

    def add(self, turns: int, points: int) -> None:
        self.runs += 1
        self.turns += turns
        self.repeat_points += points


def _group_details(
    sc: Scenario,
    records: _Records,
    keys: frozenset[KnowledgeId],
    config: MetaConfig,
) -> tuple[dict[str, Fraction], dict[str, int]]:
    """按角色、开局、策略再按结局类型分组；撤离比所用的首通积分另计。"""
    endings = {e.id: e for e in sc.endings}
    details: dict[str, Fraction] = {}
    first: dict[str, int] = defaultdict(int)
    for role, ctx, policy in sorted(records, key=lambda k: (k[0], _entry_name(k[1]), k[2])):
        runs = records[role, ctx, policy]
        if not runs:
            continue
        prefix = f"sim.{role}.{_entry_name(ctx)}.{policy}"
        buckets: dict[str, _Totals] = defaultdict(_Totals)
        wins = 0
        for number, run in enumerate(runs):
            ending = endings[run.ending] if run.ending is not None else None
            kind = ending.type if ending else None
            meta = ending.meta if ending else None
            seen = len(keys.intersection(run.scoring_knowledge))
            difficulty = sc.meta.difficulty
            repeat = score(kind, meta, seen, len(keys), difficulty, False, config)
            turns = len(run.logs)
            buckets[kind.value if kind else "unfinished"].add(turns, repeat)
            if kind == EndingType.true_end:
                wins += 1
                if seen == 0:
                    buckets["true_end.zero_knowledge"].add(turns, repeat)
                    # 多个真结局可有不同奖励等级，不能只报合并后的均值。
                    detail = f"{prefix}.true_end.zero_knowledge.run.{number}.repeat_points"
                    details[detail] = Fraction(repeat)
            elif kind == EndingType.hidden and meta and is_safe_outcome(meta.outcome):
                buckets["hidden.safe"].add(turns, repeat)
            if role == "baseline" and policy in ("informed", "evacuate"):
                first[policy] += score(kind, meta, seen, len(keys), difficulty, True, config)
        details[f"{prefix}.runs"] = Fraction(len(runs))
        details[f"{prefix}.true_rate"] = Fraction(wins, len(runs))
        details[f"{prefix}.mean_turns"] = Fraction(sum(len(r.logs) for r in runs), len(runs))
        if policy == "evacuate":
            details[f"{prefix}.fallback_count"] = Fraction(sum(r.fallback_count for r in runs))
            details[f"{prefix}.guaranteed_at_entry"] = Fraction(
                all(r.guaranteed_at_entry for r in runs)
            )
        for category, bucket in sorted(buckets.items()):
            name = f"{prefix}.{category}"
            details[f"{name}.runs"] = Fraction(bucket.runs)
            details[f"{name}.turns"] = Fraction(bucket.turns)
            details[f"{name}.repeat_points"] = Fraction(bucket.repeat_points)
            details[f"{name}.repeat_points_per_run"] = Fraction(bucket.repeat_points, bucket.runs)
    return details, first


def _registered(
    sc: Scenario,
    samples: _Samples,
    first: Mapping[str, int],
    full_text: bool,
) -> tuple[dict[str, Fraction], dict[str, str]]:
    values: dict[str, Fraction] = {}
    missing = {"mid_divergence": "未定义"}
    base = samples["baseline"]
    greedy = base.get("greedy", [])
    informed = base.get("informed", [])
    if greedy and informed:
        counts = sorted(n for r in (*greedy, *informed) for n in r.option_counts)
        if counts:
            low, high = (len(counts) - 1) // 2, len(counts) // 2
            values["option_density"] = Fraction(counts[low] + counts[high], 2)
    if greedy:
        droughts = [longest_false_run(new_info_flags(sc, r)) for r in greedy]
        values["info_drought_p90"] = Fraction(p90_nearest_rank(droughts))
        routes = mean_pairwise_edit_distance([route_sequence(sc, r) for r in greedy])
        if routes is not None:
            values["route_diversity"] = routes
    if not full_text:
        missing["turn_chars_p95"] = "未到阶段"
    elif chars := [n for r in greedy for n in r.turn_chars]:
        values["turn_chars_p95"] = Fraction(_rank(chars, 95))

    original = [r for p in _ORIGINAL for r in base.get(p, [])]
    if original:
        values["ending_diversity"] = Fraction(
            len({r.ending for r in original if r.ending is not None})
        )

    true_ids = {e.id for e in sc.endings if e.type == EndingType.true_end}

    def wins(runs: list[RunRecord]) -> int:
        return sum(r.ending in true_ids for r in runs)

    for role, name in (("baseline", "informed_true_rate"), ("weak", "weak_informed_true_rate")):
        if runs := samples[role].get("informed"):
            values[name] = Fraction(wins(runs), len(runs))

    for role, name in (
        ("baseline", "knowledge_gap"),
        ("strong", "strong_knowledge_gap"),
        ("strong_hook", "hook_knowledge_gap"),
    ):
        group = samples[role]
        if role == "strong_hook" and not sc.structure.entry_hooks:
            missing[name] = "不适用（无钩子）"
        elif group.get("informed") and group.get("greedy"):
            values[name] = Fraction(
                wins(group["informed"]) - wins(group["greedy"]), len(group["informed"])
            )

    evacuate = base.get("evacuate")
    if evacuate and not all(r.guaranteed_at_entry for r in evacuate):
        missing["survive_floor_ratio"] = "无保证撤离"
    elif evacuate and informed:
        if first["informed"] == 0:
            missing["survive_floor_ratio"] = "知情型零收益"
        else:
            values["survive_floor_ratio"] = Fraction(first["evacuate"], first["informed"])
    return values, missing


def evaluate_metrics(
    sc: Scenario,
    idx: ScenarioIndex,
    records: _Records,
    metrics: MetricsConfig,
    *,
    config: MetaConfig,
    key_knowledge_ids: tuple[KnowledgeId, ...],
    full_text: bool = True,
) -> Report:
    """计算 M3 统计与缺值原因。发行汇总器负责整张矩阵及硬指标的完备性。"""
    samples = _samples(records)
    keys = frozenset(key_knowledge_ids)
    if not keys or len(keys) != len(key_knowledge_ids) or not keys.issubset(idx.knowledge_ids):
        raise ValueError("关键知识必须非空、无重复且属于剧本")
    details, first = _group_details(sc, records, keys, config)
    values, missing = _registered(sc, samples, first, full_text)
    issues: list[Issue] = []
    for threshold in metrics.thresholds:
        name = threshold.name
        if name not in values:
            continue
        value = values[name]
        if threshold.accepts(value.numerator, value.denominator):
            continue
        hard = threshold.kind == "hard"
        issues.append(
            Issue(
                code=metric_code(name, hard),
                severity=Severity.error if hard else Severity.warning,
                message=f"指标 {name} = {value}，要求 min={threshold.min}、max={threshold.max}",
                refs=[name],
                layer="V4",
            )
        )
    # 所有阈值比较结束后才转换成用于展示的小数。
    stats = [(n, float(values[n])) for n in SIM_METRICS if n in values]
    stats.extend((n, float(v)) for n, v in details.items())
    return Report(
        scenario_id=sc.meta.id,
        issues=issues,
        stats=stats,
        stats_missing=[(n, missing.get(n, "样本不足")) for n in SIM_METRICS if n not in values],
    )


def sim_metrics(
    sc: Scenario,
    idx: ScenarioIndex,
    records: Mapping[tuple[str, EntryContext, str], list[RunRecord]],
    metrics: MetricsConfig,
    *,
    config: MetaConfig,
    key_knowledge_ids: tuple[KnowledgeId, ...],
) -> tuple[list[Issue], list[tuple[str, float]]]:
    """C0 SimMetricsFn 的全文接口。"""
    report = evaluate_metrics(
        sc, idx, records, metrics, config=config, key_knowledge_ids=key_knowledge_ids
    )
    return report.issues, report.stats
