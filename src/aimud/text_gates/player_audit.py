"""独立于 M3 的路径与测量审计。不得把机械可解率解释为玩家读懂率。"""

from collections import Counter, deque
from collections.abc import Sequence
from math import log2
from typing import Any

from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import derivable
from aimud.contracts.effects import GrantKnowledge
from aimud.contracts.enums import EndingType
from aimud.contracts.pipeline import BlindInferenceTrial
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import LogicalKey, ScenarioIndex, knowledge_set


def control_quality(trials: Sequence[BlindInferenceTrial]) -> dict[str, dict[str, Any]]:
    """固定位置作答与内容泄题是不同的风险。保留预注册统计和所有原始试次。"""
    result = {}
    for cp in dict.fromkeys(t.choice_point_id for t in trials):
        group = [t for t in trials if t.choice_point_id == cp]
        counts = Counter(t.options_only_pick for t in group)
        ratios = [n / len(group) for n in counts.values()]
        result[cp] = dict(
            permutations=len({t.permutation for t in group}),
            entropy_bits=-sum(p * log2(p) for p in ratios),
            concentration=max(ratios),
            position_locked=len(counts) == 1,
        )
    return result


# 显示位会被压缩。只保留对反例判定有影响的历史，避免枚举整条路径树。
type _Node = tuple[LogicalKey, int, bool, bool, bool, bool]


def player_paths(sc: Scenario, idx: ScenarioIndex, graph: Analysis) -> dict[str, Any]:
    """空装入口最短路径。每题只在全组可选时计一次，知识使用作答前的幕内投影。"""
    data = sc.structure.archetype_data
    by_action = {
        c.action: (i, c.is_correct)
        for i, cp in enumerate(data.choice_points)
        for c in cp.candidates
    }
    mids = sum(1 << i for i, cp in enumerate(data.choice_points) if cp.stage == "mid")
    all_questions = (1 << len(data.choice_points)) - 1
    wins = {e.id for e in sc.endings if e.type == EndingType.true_end}
    actions = [a for s in sc.scenes for a in s.actions]
    grants = {
        (a.id, outcome): [e.k for e in block.effects if isinstance(e, GrantKnowledge)]
        for a in actions
        for outcome, block in a.outcomes
    }
    ready: dict[LogicalKey, set[int]] = {}
    questions = {}
    for i, cp in enumerate(data.choice_points):
        total = proved = 0
        reads: set[tuple[str, ...]] = set()
        displays: set[tuple[Any, ...]] = set()
        candidates = {c.action for c in cp.candidates}
        for key in graph.keys():  # noqa: SIM118
            state = graph.state(key)
            if state.scene != cp.scene:
                continue
            labels = tuple(
                (m.action, m.label) for m in graph.menu(key) if m.enabled and m.action in candidates
            )
            if len(labels) != len(candidates):
                continue
            baseline = graph.in_baseline(key)
            total += baseline
            known = knowledge_set(idx, state)
            if set(cp.infer_from) <= derivable(data, known):
                ready.setdefault(key, set()).add(i)
                materials = tuple(sorted(known))
                displays.update((materials, labels, ctx) for ctx in graph.sources(key))
                if baseline:
                    reads.add(materials)
                    proved += 1
        ordered = sorted(reads, key=lambda ks: (len(ks), ks))
        questions[cp.id] = dict(
            selectable=total,
            unproved=total - proved,
            baseline_sets=len(reads),
            contexts=len(displays),
            weakest=ordered[:1],
            most_distractors=ordered[-1:],
        )
    total_grants = repeated = 0
    for key in graph.keys():  # noqa: SIM118
        known = knowledge_set(idx, graph.state(key))
        for edge in graph.edges(key):
            if edge.outcome is None:
                continue
            for k in grants[edge.action, edge.outcome]:
                total_grants += 1
                repeated += k in known

    events = {ev.id for ev in sc.events if any(isinstance(e, GrantKnowledge) for e in ev.effects)}
    root: _Node = (graph.entry_keys[0][1], 0, True, True, True, True)
    queue = deque([root])
    parents: dict[_Node, tuple[_Node, str] | None] = {root: None}
    paths: dict[str, list[str]] = {}

    def remember(name: str, node: _Node, action: str) -> None:
        if name in paths:
            return
        path = [action]
        while (parent := parents[node]) is not None:
            node, step = parent
            path.append(step)
        paths[name] = path[::-1]

    while queue:
        node = key, mask, wrong, correct, proved_all, empty = queue.popleft()
        for edge in graph.edges(key):
            if edge.fault or edge.target is None:
                continue
            seen, failed, right, proof = mask, wrong, correct, proved_all
            if choice := by_action.get(edge.action):
                number, good = choice
                seen |= 1 << number
                failed &= not (good and (1 << number) & mids)
                right &= good
                proof &= number in ready.get(key, ())
            still_empty = empty and not (
                graph.state(key).knowledge
                or graph.state(edge.target).knowledge
                or (edge.outcome is not None and grants[edge.action, edge.outcome])
                or events.intersection(edge.events_fired)
            )
            if edge.ended:
                if edge.ended in wins:
                    remember("true", node, edge.action)
                    if still_empty:
                        remember("zero_knowledge", node, edge.action)
                    if mids and seen & mids == mids and failed:
                        remember("all_mid_wrong", node, edge.action)
                        if still_empty:
                            remember("zero_and_wrong", node, edge.action)
                        if proof:
                            remember("all_mid_wrong_with_proof", node, edge.action)
                    if right and proof and seen == all_questions:
                        remember("all_proven", node, edge.action)
                continue
            nxt = (edge.target, seen, failed, right, proof, still_empty)
            if nxt not in parents:
                parents[nxt] = node, edge.action
                queue.append(nxt)
    return dict(
        questions=questions,
        paths=paths,
        direct_grants=total_grants,
        repeat_grants=repeated,
        checks=sum(a.check is not None for a in actions),
        wait=sum(a.time_cost > 0 and all(not b.effects for _, b in a.outcomes) for a in actions),
        free=sum(a.time_cost == 0 for a in actions),
    )
