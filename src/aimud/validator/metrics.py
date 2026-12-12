"""M2 负责的 7 个指标与阈值判定（C0 第 13.2 节；T-M2 内部设计第 5 节）。"""

from __future__ import annotations

from aimud.contracts.config import MetricsConfig
from aimud.contracts.effects import GiveItem, GrantKnowledge
from aimud.contracts.enums import Intensity, Severity
from aimud.contracts.issues import Issue, metric_code
from aimud.contracts.scenario import Scenario, is_display
from aimud.validator.properties import INF, Properties
from aimud.validator.search import Graph

M2_METRICS: tuple[str, ...] = (
    "meaningful_ratio",
    "display_ratio",
    "clock_pressure",
    "luck_dependency",
    "cost_dilemmas",
    "safe_min_turns",
    "timeout_silent_turns",
)


def cost_dilemma_count(sc: Scenario) -> int:
    """非展示行为中，至少一个结果既授予知识 / 物品、又带 mid 或 heavy 代价的个数。"""
    n = 0
    for scene in sc.scenes:
        for a in scene.actions:
            if is_display(a):
                continue
            for _, b in a.outcomes:
                gives = any(isinstance(e, GrantKnowledge | GiveItem) for e in b.effects)
                heavy = any(c.intensity in (Intensity.mid, Intensity.heavy) for c in b.cost_tags)
                if gives and heavy:
                    n += 1
                    break
    return n


def compute_metrics(g: Graph, props: Properties) -> list[tuple[str, float | None]]:
    """按 ``M2_METRICS`` 顺序返回 (名称, 值)；无值为 None；运气依赖度 ∞ 以 None 记。"""
    sc = g.sc
    all_actions = [a for scene in sc.scenes for a in scene.actions]
    nondisplay = [a for a in all_actions if not is_display(a)]
    total = len(all_actions)
    meaningful: float | None = None
    if nondisplay:
        meaningful = sum(1 for a in nondisplay if a.id in g.meaningful) / len(nondisplay)
    display_ratio = (total - len(nondisplay)) / total if total else None
    clock: float | None = None
    d0 = props.dist_true.get(g.s0)
    if d0 is not None:
        clock = d0 / (g.idx.ticks * g.idx.steps_per_tick)
    luck: float | None = None if props.luck >= INF else float(props.luck)
    return [
        ("meaningful_ratio", meaningful),
        ("display_ratio", display_ratio),
        ("clock_pressure", clock),
        ("luck_dependency", luck),
        ("cost_dilemmas", float(cost_dilemma_count(sc))),
        ("safe_min_turns", None if props.safe_min_turns is None else float(props.safe_min_turns)),
        ("timeout_silent_turns", float(props.timeout_silent)),
    ]


def metric_issues(
    values: list[tuple[str, float | None]], props: Properties, metrics: MetricsConfig
) -> list[Issue]:
    """遍历阈值，只处理 M2 的 7 个指标；无值跳过，运气依赖度 ∞ 视为超过 max。"""
    vals = dict(values)
    out: list[Issue] = []
    for th in metrics.thresholds:
        name = th.name
        if name not in vals:
            continue
        v = vals[name]
        if v is None:
            if name == "luck_dependency" and props.luck >= INF:
                bad = th.max is not None
                shown = "∞"
            else:
                continue
        else:
            bad = (th.min is not None and v < th.min) or (th.max is not None and v > th.max)
            shown = f"{v:g}"
        if not bad:
            continue
        hard = th.kind == "hard"
        out.append(
            Issue(
                code=metric_code(name, hard),
                severity=Severity.error if hard else Severity.warning,
                message=f"指标 {name} = {shown}，要求 min={th.min}、max={th.max}",
                refs=[name],
                layer="V4",
            )
        )
    return out
