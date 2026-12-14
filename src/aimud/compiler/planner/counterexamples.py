"""把校验反例归回上游决定。只排除已证伪的组合，不改变门槛、策略或状态语义。"""

from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations

from aimud.archetypes import InvestigationPlugin
from aimud.contracts import issues as c
from aimud.contracts.analysis import Analysis, Edge, PathUsage
from aimud.contracts.archetypes.investigation import infer_closure, key_knowledge, proof_closure
from aimud.contracts.conditions import CondClockCmp
from aimud.contracts.effects import GrantKnowledge
from aimud.contracts.enums import Repeat
from aimud.contracts.patch import PatchSet, ReplaceCondition, SetField
from aimud.contracts.pipeline import StructuralScenario, content_digest, strip_texts
from aimud.contracts.scenario import Scenario, is_display
from aimud.contracts.state import LogicalKey, build_index, has_knowledge, knowledge_set
from aimud.repair import apply_patch_set
from aimud.repair.router import safe_issue_refs

# 先处理搜索被截断、写入/投影等上游问题，再处理下游的不可达和模拟失败。
_GROUPS = {
    "capacity": (c.E_STATE_BUDGET, c.E_EDGE_BUDGET, c.E_BRANCH_BUDGET, c.E_DIM_LIMIT),
    "delivery": (c.E_SUMMARY_UNDELIVERED, c.E_SUMMARY_DEF, c.E_ACT_SCOPE, c.E_ACT_ADVANCE),
    "guard": (c.E_CP_GATED, c.E_CP_UNIFORM, c.E_CP_CONSUME, c.E_CP_SHARED, c.E_POLARITY),
    "entry": (
        c.E_EVENT_AT_ENTRY,
        c.E_EVENT_AT_INIT,
        c.E_OFFSET_DEF,
        c.E_HOOK_DEF,
        c.E_HOOK_NO_WITNESS,
        c.W_HOOK_EXCLUSIVE,
    ),
    "evidence": (c.E_REDUNDANCY, c.E_REDUNDANCY_FINAL, c.E_CP_UNINFERABLE),
    "cost": (
        c.E_TIER_EVENT_REF,
        c.E_TERMINAL_TAGS,
        c.E_DEAD_EVENT,
        c.metric_code("cost_dilemmas", False),
        c.metric_code("luck_dependency", True),
    ),
    "consequence": (
        c.E_CP_MID_NO_EFFECT,
        c.E_CP_FINAL_NO_EFFECT,
        c.E_CP_FINAL_BYPASS,
        c.E_CP_CROSS_ACT,
        c.E_DOOM_UNCONTROLLED,
        c.E_NO_SAFE_ENDING,
    ),
    "clock": (
        c.E_TIME_COST,
        c.E_CLOCK_KEYS,
        c.E_CLOCK_END_UNBOUND,
        c.E_TIMEOUT_OMEN_MISSING,
        c.metric_code("clock_pressure", True),
    ),
    "variant": (c.E_TEXT_DEAD_VARIANT, c.E_VARIANT_DEFAULT, c.E_CP_ASYMMETRIC),
    "menu": (
        c.E_NO_MENU_PLAN,
        c.E_NO_ALWAYS_ACTION,
        *(
            c.metric_code(name, True)
            for name in (
                "option_density",
                "informed_true_rate",
                "weak_informed_true_rate",
                "knowledge_gap",
                "strong_knowledge_gap",
                "info_drought_p90",
                "turn_chars_p95",
            )
        ),
    ),
}


def classify(codes: Sequence[str]) -> str:
    """候选搜索的首个重排方向。警告不能掩盖同轮的硬错误。"""
    blockers = {code for code in codes if not code.startswith("W_")}
    focus = blockers or set(codes)
    return next((key for key, group in _GROUPS.items() if focus.intersection(group)), "topology")


@dataclass(frozen=True, slots=True)
class BlockedGrant:
    """最短基线执行见证。step 是本幕动作完成步，first 是路径中先授予的来源。"""

    knowledge: str
    source: str
    step: int
    first: str | None
    trace: tuple[str, ...]


@dataclass(frozen=True, order=True, slots=True)
class Arrival:
    action: str
    scene: str
    offset: int
    hooks: tuple[str, ...]
    reachable_safe: bool


@dataclass(frozen=True, slots=True)
class Counterexample:
    code: str
    decision: str
    owners: tuple[str, ...]
    trace: tuple[str, ...]
    signature: str
    sources: tuple[PathUsage, ...] = ()
    blocked: tuple[BlockedGrant, ...] = ()
    coupled: tuple[tuple[str, str, str], ...] = ()
    arrivals: tuple[Arrival, ...] = ()
    # 只统计候选全可选时同一真实状态中同时持有的证据，禁止合并不同路径。
    observations: tuple[tuple[str, ...], ...] = ()


def _blocked(sc: Scenario, graph: Analysis, paths: Sequence[PathUsage]) -> tuple[BlockedGrant, ...]:
    """沿真实边找失效来源。动作在事件之前，出队次序取 M1 给出的 events_fired。"""
    missing = {(p.src, p.knowledge) for p in paths if not p.effective}
    if not missing:
        return ()
    idx = build_index(sc)
    actions = {a.id: a for s in sc.scenes for a in s.actions}
    writes = {
        (a.id, outcome): tuple(e.k for e in b.effects if isinstance(e, GrantKnowledge))
        for a in actions.values()
        for outcome, b in a.outcomes
    }
    events = {
        ev.id: tuple(e.k for e in ev.effects if isinstance(e, GrantKnowledge)) for ev in sc.events
    }

    def grants(edge: Edge) -> Iterator[tuple[str, str]]:
        if edge.outcome is not None:
            for k in writes[edge.action, edge.outcome]:
                yield edge.action, k
        for event in edge.events_fired:
            for k in events[event]:
                yield event, k

    start = graph.entry_keys[0][1]
    queue = deque([start])
    predecessor: dict[LogicalKey, tuple[LogicalKey, Edge]] = {}
    found = []
    while queue and missing:
        key = queue.popleft()
        for edge in graph.edges(key):
            if edge.target is None:
                continue
            if edge.target != start and edge.target not in predecessor:
                predecessor[edge.target] = key, edge
                queue.append(edge.target)
            for pair in grants(edge):
                if pair not in missing:
                    continue
                missing.remove(pair)
                src, kn = pair
                route = [(key, edge)]
                while route[-1][0] != start:
                    route.append(predecessor[route[-1][0]])
                route.reverse()
                # 已被投影掉的旧材料不计入新幕。核对每一步执行前实际可见的知识。
                first = None
                for before, transition in route:
                    if not has_knowledge(idx, graph.state(before), kn):
                        first = next((s for s, k in grants(transition) if k == kn), None)
                found.append(
                    BlockedGrant(
                        kn,
                        src,
                        graph.state(key).step + actions[edge.action].time_cost,
                        first,
                        tuple(e.action for _, e in route),
                    )
                )
    return tuple(found)


def _arrivals(graph: Analysis, scenes: set[str]) -> tuple[Arrival, ...]:
    """同一入口保留前驱开局来源。不能把合并后所有来源归给同一条边。"""
    result = set()
    for key in graph.keys():  # noqa: SIM118 - Analysis 仅提供 keys()
        for edge in graph.edges(key):
            if not edge.advanced or edge.target is None:
                continue
            state = graph.state(edge.target)
            if state.scene in scenes:
                for context in graph.sources(key):
                    result.add(
                        Arrival(
                            edge.action,
                            state.scene,
                            state.step,
                            tuple(sorted(context.hooks)),
                            graph.dist_safe(edge.target) is not None,
                        )
                    )
    return tuple(sorted(result))


def diagnose(sc: Scenario, issue: c.Issue, analysis: Analysis | None = None) -> Counterexample:
    """诊断只读 M2 的判决和真实图。签名绑定完整结构决定，不能将单次失败外推到其他布局。"""
    decision = classify([issue.code])
    trace = tuple(step.action for step in issue.trace or ())
    owners = {ref.partition("/")[0] for ref in safe_issue_refs(issue) if "_" in ref}
    if trace:
        owners.add(trace[-1])
    sources: tuple[PathUsage, ...] = ()
    blocked: tuple[BlockedGrant, ...] = ()
    coupled: list[tuple[str, str, str]] = []
    arrivals: tuple[Arrival, ...] = ()
    observations = set()
    for cp in sc.structure.archetype_data.choice_points:
        if cp.id not in owners:
            continue
        members = {c.action for c in cp.candidates}
        owners.update(members)
        if issue.code == c.E_CP_UNINFERABLE and analysis is not None:
            keys = infer_closure(sc, cp)
            owners.update(proof_closure(sc, cp))
            idx = build_index(sc)
            for key in analysis.keys():  # noqa: SIM118 - Analysis 仅提供 keys()
                state = analysis.state(key)
                if state.scene != cp.scene or not analysis.in_baseline(key):
                    continue
                enabled = {m.action for m in analysis.menu(key) if m.enabled}
                if members <= enabled:
                    observations.add(tuple(sorted(keys & knowledge_set(idx, state))))

    if decision == "evidence" and analysis is not None:
        knowledge = key_knowledge(sc) & owners
        sources = tuple(p for p in analysis.path_usage if p.knowledge in owners)
        owners.update(p.src for p in sources)
        blocked = _blocked(sc, analysis, sources)
        for lost in blocked:
            owners.update(lost.trace)
            if lost.first:
                owners.add(lost.first)
        scenes, gates = InvestigationPlugin._path_attrs(sc)
        owners.update(key for key, refs in gates.items() if refs & knowledge)
        for left, right in combinations((p for p in sources if p.effective), 2):
            if left.knowledge == right.knowledge and not InvestigationPlugin._indep(
                left.src, right.src, scenes, gates
            ):
                coupled.extend(
                    (left.src, right.src, var) for var in sorted(gates[left.src] & gates[right.src])
                )
    elif decision == "capacity":
        for s in sc.scenes:
            if s.act in owners:
                owners.update(a.id for a in s.actions if a.repeat == Repeat.once)
    elif issue.code == c.E_DEAD_EVENT:
        for tier in sc.qualities.tiered:
            if any(x.event in owners for x in tier.cross_events):
                owners.add(tier.id)
        if any(e.id in owners and isinstance(e.when, CondClockCmp) for e in sc.events):
            decision = "clock"
    elif issue.code == c.metric_code("clock_pressure", True):
        owners.update(a.id for a in sc.structure.acts)
    elif issue.code == c.metric_code("option_density", True) and analysis is not None:
        # M3 统计只能否决本次布局。以全图实际可选项最多的界面作为重排候选。
        real = {a.id for s in sc.scenes for a in s.actions if not is_display(a)}
        maxima: dict[str, int] = {}
        for key in analysis.keys():  # noqa: SIM118 - Analysis 仅提供 keys()
            if analysis.in_baseline(key):
                scene = analysis.state(key).scene
                size = sum(m.enabled and m.action in real for m in analysis.menu(key))
                maxima[scene] = max(maxima.get(scene, 0), size)
        largest = max(maxima.values(), default=0)
        owners.update(s for s, n in maxima.items() if n == largest)
    elif (
        issue.code in (c.E_DOOM_UNCONTROLLED, c.E_DEAD_ACTION, c.E_GREY_FOREVER)
        and analysis is not None
    ):
        targets = {s.id for s in sc.scenes if any(a.id in owners for a in s.actions)}
        if issue.code == c.E_DOOM_UNCONTROLLED and issue.trace:
            # 仅取判决指定开局与预言机分支，不能误诊同一动作的另一个坏结果。
            entries = dict(analysis.entry_keys)
            key = entries[issue.trace[0].entry_context or analysis.entry_keys[0][0]]
            for step in issue.trace:
                matching = [
                    edge.target
                    for edge in analysis.edges(key)
                    if edge.action == step.action
                    and edge.trace == step.answers
                    and edge.target is not None
                ]
                if len(matching) != 1:
                    raise ValueError(c.E_REPLAY_DIVERGED)
                key = matching[0]
            targets = {analysis.state(key).scene}
        arrivals = _arrivals(analysis, targets)
        if arrivals:
            decision = "entry"
        for scene_obj in sc.scenes:
            if scene_obj.id in targets:
                owners.add(scene_obj.act)
                owners.update(a.id for a in scene_obj.actions)
    return Counterexample(
        issue.code,
        decision,
        tuple(sorted(owners)),
        trace,
        content_digest(strip_texts(sc)),
        sources,
        blocked,
        tuple(coupled),
        arrivals,
        tuple(sorted(observations)),
    )


def revisions(
    draft: StructuralScenario, rejected: Counterexample, proposals: Iterable[PatchSet]
) -> Iterator[StructuralScenario]:
    """在本机预批准的结构替代项里只试相关决定，跳过失败组合与重复提案。

    本函数不提交、不授予通过。调用者仍须将每个新候选交 G5.5 全部门禁。
    """
    if content_digest(draft) != rejected.signature:
        raise ValueError(c.E_HASH_MISMATCH)
    known = {rejected.signature}
    focus = set(rejected.owners)
    for scene in draft.scenes:
        if scene.id in focus or any(a.id in focus for a in scene.actions):
            focus.update(a.id for a in scene.actions)
    for act in draft.structure.acts:
        events = {ev for tick in act.clock.ticks for ev in tick.events}
        if events & focus:
            focus.update(events)
    for patch in proposals:
        if patch.mode != "structural" or not all(
            isinstance(op, SetField | ReplaceCondition) and op.target in focus for op in patch.ops
        ):
            continue
        candidate, _ = apply_patch_set(draft, patch)
        if (
            candidate.truth != draft.truth
            or candidate.structure.archetype_data != draft.structure.archetype_data
        ):
            continue  # 不把换题、换解当成机械重排。
        digest = content_digest(candidate)
        if digest not in known:
            known.add(digest)
            yield candidate
