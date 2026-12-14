"""从基线图选取最短作答前缀，并用解释器恢复该路径上的真实笔记与菜单。"""

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass, field

from aimud.archetypes.investigation import InvestigationPlugin
from aimud.contracts import issues
from aimud.contracts.analysis import Analysis, Edge
from aimud.contracts.archetypes.investigation import ChoicePoint, derivable
from aimud.contracts.enums import Outcome, ScaleTier
from aimud.contracts.interpreter_api import IllegalAction, ScenarioFault
from aimud.contracts.oracle import (
    AppliedModifier,
    CheckQuery,
    ChoiceTrace,
    CostQuery,
    DispositionQuery,
)
from aimud.contracts.pipeline import content_digest
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    knowledge_set,
    logical_key,
    seen_knowledge_set,
)
from aimud.interpreter import initial_state, menu, select_variant, step


@dataclass(frozen=True, slots=True)
class Witness:
    notes: tuple[str, ...]
    labels: tuple[str, ...]  # 按候选声明顺序对应，盲测另行排列。
    # 仅供编译和审计。盲测消息只从上面两个字段显式构造。
    knowledge_ids: tuple[str, ...] = field(default=(), compare=False)
    actions: tuple[str, ...] = field(default=(), compare=False)
    action_ids: tuple[str, ...] = field(default=(), compare=False)
    label_indices: tuple[int, ...] = field(default=(), compare=False)
    path_hash: str = field(default="", compare=False)


class _TraceOracle:
    """只喂入 M2 选中叶的答案。每步结束另验完整询问键序列和目标状态。"""

    def __init__(self, trace: ChoiceTrace):
        self.answers = iter(answer for _, answer in trace)

    def check(self, q: CheckQuery) -> Outcome:
        answer = next(self.answers, None)
        if not isinstance(answer, Outcome):
            raise ValueError(issues.E_REPLAY_DIVERGED)
        return answer

    def _delta(self) -> int:
        answer = next(self.answers, None)
        if type(answer) is not int:
            raise ValueError(issues.E_REPLAY_DIVERGED)
        return answer

    def cost(self, q: CostQuery) -> int:
        return self._delta()

    def disposition(self, q: DispositionQuery) -> int:
        return self._delta()

    def applied(self) -> tuple[AppliedModifier, ...]:
        return ()

    def numeric_state(self) -> tuple[int | None, ...]:
        return ()


# 只保留前驱键和边序号，避免为每个状态保留一条完整轨迹。
type _Parents = dict[LogicalKey, tuple[LogicalKey, int] | None]


def _replay(
    sc: Scenario,
    idx: ScenarioIndex,
    analysis: Analysis,
    parents: _Parents,
    start: State,
    target: LogicalKey,
    cp: ChoicePoint,
) -> Witness:
    path: list[Edge] = []
    while (parent := parents[target]) is not None:
        target, position = parent
        path.append(analysis.edges(target)[position])

    state = start
    granted: list[str] = []
    prefix: list[object] = []
    for edge in reversed(path):
        try:
            result = step(sc, idx, state, edge.action, _TraceOracle(edge.trace))
        except (IllegalAction, ScenarioFault) as exc:
            raise ValueError(issues.E_REPLAY_DIVERGED) from exc
        if result.log.trace != edge.trace or logical_key(result.state) != edge.target:
            raise ValueError(issues.E_REPLAY_DIVERGED)
        log = result.log
        prefix.append(
            (
                edge.action,
                edge.trace,
                log.outcome,
                log.scene_before,
                log.scene_after,
                log.events_fired,
                log.ticks_crossed,
                log.act_advanced,
                log.knowledge_granted,
            )
        )
        state = result.state
        # M1 已按动作、事件的实际执行顺序去重，换幕投影不清除 seen_knowledge。
        granted.extend(result.log.knowledge_granted)
    if set(granted) != seen_knowledge_set(idx, state):
        raise ValueError(issues.E_REPLAY_DIVERGED)
    journal = {k.id: k.journal for k in sc.qualities.knowledge}
    labels = {item.action: item.label for item in menu(sc, idx, state) if item.enabled}
    if not all(c.action in labels for c in cp.candidates):
        raise ValueError(issues.E_REPLAY_DIVERGED)
    candidates = tuple(c.action for c in cp.candidates)
    variants = {a.id: a.label for scene in sc.scenes if scene.id == cp.scene for a in scene.actions}
    indices = tuple(select_variant(sc, idx, state, variants[a]) for a in candidates)
    return Witness(
        tuple(journal[k] for k in granted),
        tuple(labels[a] for a in candidates),
        tuple(granted),
        tuple(e.action for e in reversed(path)),
        candidates,
        indices,
        content_digest([start.scene, prefix, candidates, indices]),
    )


def _final_proof(cp: ChoicePoint, edges: Sequence[Edge], analysis: Analysis) -> bool:
    winners = {
        edge.action
        for edge in edges
        if edge.fault is None
        and edge.target is not None
        and analysis.dist_true(edge.target) is not None
    }
    return all((candidate.action in winners) == candidate.is_correct for candidate in cp.candidates)


def build_witnesses(sc: Scenario, idx: ScenarioIndex, analysis: Analysis) -> dict[str, Witness]:
    """按 c0 单源 BFS 找见证。同长度时遵循 M2 的菜单、答案顺序。"""
    data = sc.structure.archetype_data
    by_scene: dict[str, list[ChoicePoint]] = defaultdict(list)
    possible_cross = set()
    for cp in data.choice_points:
        by_scene[cp.scene].append(cp)
        if cp.stage == "mid" and idx.scene_act[cp.scene] != idx.act_ids[-1]:
            possible_cross.add(cp.id)
    masks = InvestigationPlugin._safe_scenes(idx, analysis) if possible_cross else {}
    start = initial_state(sc, idx)
    first = logical_key(start)
    if not analysis.entry_keys or first != analysis.entry_keys[0][1]:
        raise ValueError(issues.E_REPLAY_DIVERGED)
    parents: _Parents = {first: None}
    queue = deque([first])
    inferable: dict[str, LogicalKey] = {}
    proven: dict[str, LogicalKey] = {}
    while queue and len(proven) < len(data.choice_points):
        key = queue.popleft()
        state = analysis.state(key)
        edges = analysis.edges(key)
        if state.scene in by_scene:
            enabled = {item.action for item in analysis.menu(key) if item.enabled}
            derived = derivable(data, knowledge_set(idx, state))
            for cp in by_scene[state.scene]:
                if cp.id in proven or not set(cp.infer_from) <= derived:
                    continue
                if not all(c.action in enabled for c in cp.candidates):
                    continue
                inferable.setdefault(cp.id, key)
                if cp.stage == "final" and not _final_proof(cp, edges, analysis):
                    continue
                if cp.id in possible_cross and not InvestigationPlugin._cross_act(
                    cp, idx, edges, masks
                ):
                    continue
                proven[cp.id] = key

        for position, edge in enumerate(edges):
            child = edge.target
            if (
                edge.fault is not None
                or edge.ended is not None
                or child is None
                or child in parents
            ):
                continue
            if analysis.in_baseline(child):
                parents[child] = (key, position)
                queue.append(child)

    for cp in data.choice_points:
        if cp.id not in inferable:
            raise ValueError(f"{issues.E_CP_UNINFERABLE}: {cp.id}")
        if cp.stage == "final" and cp.id not in proven:
            raise ValueError(f"{issues.E_CP_FINAL_NO_EFFECT}: {cp.id}")
    # §6.5 要求中档至少一题证明跨幕差异，其余中段题仍取最短可推理前缀。
    if sc.meta.scale == ScaleTier.medium and possible_cross.isdisjoint(proven):
        raise ValueError(issues.E_CP_CROSS_ACT)
    return {
        cp.id: _replay(sc, idx, analysis, parents, start, proven.get(cp.id, inferable[cp.id]), cp)
        for cp in data.choice_points
    }
