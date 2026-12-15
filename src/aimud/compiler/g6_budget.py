"""用正式 M3 基线贪心流和 M1 实际渲染顺序做 G6 分配。分配只指导写作，不替代正式 p95。"""

from collections import Counter
from dataclasses import dataclass

from aimud.archetypes import get_plugin
from aimud.contracts.analysis import Analysis
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE, release_metrics_config
from aimud.contracts.enums import ScaleTier
from aimud.contracts.interpreter_api import StepResult
from aimud.contracts.meta import RULES_VERSION, Catalog, Loadout
from aimud.contracts.oracle import BASELINE_PROFILE
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import State, build_index
from aimud.contracts.text import TextRef, text_length
from aimud.interpreter import render_turn, resolve_text, step
from aimud.oracle import oracle_factory
from aimud.sim import GreedyExplorerPolicy, simulate
from aimud.text_gates.witness import _TraceOracle
from aimud.validator.text_checks import _slots

type Slot = tuple[str, int]
type Turn = tuple[Slot, ...]


@dataclass(frozen=True)
class TurnBudget:
    limit: int
    counts: Counter[Turn]
    targets: dict[Slot, int]


def turn_budget(sc: Scenario, analysis: Analysis, *, catalog: Catalog | None = None) -> TurnBudget:
    idx = build_index(sc)
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    threshold = next(t for t in metrics.thresholds if t.name == "turn_chars_p95")
    assert threshold.max is not None
    limit = int(threshold.max)
    counts: Counter[Turn] = Counter()

    def record(_: int, before: State, result: StepResult) -> None:
        refs = render_turn(sc, idx, before, result)
        counts[tuple((r.slot, r.variant_index) for r in refs)] += 1

    scale = SMALL_SCALE if sc.meta.scale == ScaleTier.small else MEDIUM_SCALE
    # 只模拟空装基线一格，无需构造钩子专属的角色或重跑其余矩阵。
    simulate(
        sc,
        idx,
        GreedyExplorerPolicy(),
        oracle_factory,
        metrics.sim_runs,
        metrics.sim_seed,
        analysis,
        get_plugin(sc.meta.archetype, scale),
        loadout=Loadout(
            proficiency=BASELINE_PROFILE.proficiency,
            erosion_band=BASELINE_PROFILE.erosion_band,
            carried=(),
        ),
        catalog=catalog or Catalog(version=RULES_VERSION, items=[]),
        _on_turn=record,
    )
    # 单独给终局、换幕与非基线转场留空间。只加组合约束，不伪造模拟频次。
    sampled: set[tuple[object, ...]] = set()
    for key in analysis.keys():  # noqa: SIM118
        baseline = analysis.in_baseline(key)
        for edge in analysis.edges(key):
            if (
                edge.fault
                or edge.target is None
                or (baseline and not edge.ended and not edge.advanced)
            ):
                continue
            sig = (edge.action, edge.outcome, edge.events_fired, edge.ended, baseline)
            if sig in sampled:
                continue
            sampled.add(sig)
            state = analysis.state(key)
            turn = step(sc, idx, state, edge.action, _TraceOracle(edge.trace))
            projected = render_turn(sc, idx, state, turn)
            counts.setdefault(tuple((r.slot, r.variant_index) for r in projected), 0)
    limits = {s.name: s.limit for s in _slots(sc, idx)}
    targets: dict[Slot, int] = {}
    # 按频次从高到低分配。后续组合只能降低共享段预算，不会破坏之前的约束。
    # 重复引用按实际次数扣除。极端不可分配的组合交全文门裁定。
    for refs, _ in counts.most_common():
        caps = {key: targets.get(key, limits[key[0]]) for key in refs}
        total = sum(caps[key] - 1 for key in refs)
        room = max(0, limit - len(refs))
        for slot, cap in caps.items():
            targets[slot] = min(cap, 1 + (cap - 1) * room // max(1, total))
    return TurnBudget(limit, counts, targets)


def overlong_turns(
    sc: Scenario, analysis: Analysis, *, catalog: Catalog | None = None
) -> list[dict[str, object]]:
    """以实际组合频次排序，保留重复引用，便于 M8 定向修文。"""
    plan = turn_budget(sc, analysis, catalog=catalog)
    result: list[dict[str, object]] = []
    for refs, count in plan.counts.most_common():
        lengths = [text_length(resolve_text(sc, TextRef(slot=s, variant_index=i))) for s, i in refs]
        length = sum(lengths)
        if length <= plan.limit:
            continue
        slots = [
            {"slot": s, "variant_index": i, "chars": chars, "budget": plan.targets[s, i]}
            for (s, i), chars in zip(refs, lengths, strict=True)
        ]
        result.append({"count": count, "chars": length, "slots": slots})
    return result
