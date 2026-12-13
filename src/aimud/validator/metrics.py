"""M2 负责的 8 个指标与阈值判定（C0 第 13.2 节；T-M2 内部设计第 5 节）。"""

from __future__ import annotations

from fractions import Fraction

from aimud.contracts.config import MetricsConfig
from aimud.contracts.effects import GiveItem, GrantKnowledge
from aimud.contracts.enums import Intensity, Severity
from aimud.contracts.issues import Issue, metric_code
from aimud.contracts.scenario import Scenario, is_display
from aimud.validator.search import Graph

M2_METRICS: tuple[str, ...] = (
    "meaningful_ratio",
    "display_ratio",
    "clock_pressure",
    "luck_dependency",
    "cost_dilemmas",
    "safe_min_turns",
    "timeout_silent_turns",
    "act_states_max",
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


def compute_metrics(g: Graph) -> dict[str, Fraction | None]:
    actions = list(g.tables.actions.values())
    real = sum(not a.display for a in actions)
    return dict(
        zip(
            M2_METRICS,
            [
                Fraction(len(g.meaningful), real) if real else None,
                Fraction(len(actions) - real, len(actions)) if actions else None,
                g.pressure,
                None if g.luck[0] is None else Fraction(g.luck[0]),
                Fraction(cost_dilemma_count(g.sc)),
                None if g.turns[0] is None else Fraction(g.turns[0]),
                Fraction(g.timeout_silent),
                Fraction(max(g.view.act_state_counts)),
            ],
            strict=True,
        )
    )


def metric_issues(vals: dict[str, Fraction | None], metrics: MetricsConfig) -> list[Issue]:
    out: list[Issue] = []
    for th in metrics.thresholds:
        name = th.name
        if name not in vals:
            continue
        v = vals[name]
        if v is None:
            if name == "luck_dependency":
                bad = th.max is not None
                shown = "∞"
            else:
                continue
        else:
            bad = not th.accepts(v.numerator, v.denominator)
            shown = str(v)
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
