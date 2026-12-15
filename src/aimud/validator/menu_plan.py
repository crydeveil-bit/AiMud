"""C0-v2 §6.3 菜单保底。选择只能依赖玩家读过的文字、菜单顺序和可选性。"""

from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import groupby
from operator import attrgetter

from aimud.contracts.analysis import Analysis, Edge
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Severity, is_safe_outcome
from aimud.contracts.issues import E_NO_MENU_PLAN, Issue, TraceStep
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import LogicalKey, ScenarioIndex, State, logical_key
from aimud.contracts.text import TextRef
from aimud.interpreter import initial_state, render_opening, render_turn, resolve_text, successors

type _Turns = Callable[[LogicalKey], int | None]
type _Observation = tuple[tuple[str, ...], tuple[tuple[str, bool], ...]]


@dataclass(frozen=True, slots=True)
class _Path:
    state: State
    entry: EntryContext
    trace: tuple[TraceStep, ...] = ()


# 同一机械状态可能有不同的首访/重访屏幕，不能互相覆盖。
type _Group = dict[State, _Path]


def _costs(edges: Sequence[Edge], turns: _Turns) -> dict[str, int]:
    """每个非展示行为的最坏后继回合数。任何故障叶或无保底后继均淘汰该行为。"""
    costs: dict[str, int] = {}
    for action, leaves in groupby(edges, key=attrgetter("action")):
        worst = 0
        for leaf in leaves:
            if leaf.fault is not None or leaf.target is None:
                break
            remaining = turns(leaf.target)
            if remaining is None:
                break
            worst = max(worst, remaining)
        else:
            costs[action] = worst
    return costs


def _safe_turns(sc: Scenario, analysis: Analysis) -> _Turns:
    """优先复用校验时的递推结果；纯 Protocol 视图也可沿同一图逆拓扑计算。"""
    cached: _Turns | None = getattr(analysis, "safe_turns", None)
    if cached is not None:
        return cached
    safe = {e.id for e in sc.endings if is_safe_outcome(e.meta.outcome)}
    turns: dict[LogicalKey, int] = {}
    for key in reversed(tuple(analysis.keys())):
        ending = analysis.state(key).ended
        if ending is not None:
            if ending in safe:
                turns[key] = 0
        elif costs := _costs(analysis.edges(key), turns.get):
            turns[key] = 1 + min(costs.values())
    return turns.get


def _position(group: _Group, analysis: Analysis, turns: _Turns) -> int | None:
    common: dict[int, int] | None = None
    for state in group:
        key = logical_key(state)
        costs = _costs(analysis.edges(key), turns)
        positions = {
            i: costs[item.action]
            for i, item in enumerate(analysis.menu(key))
            if item.enabled and item.action in costs
        }
        if common is None:
            common = positions
        else:
            common = {i: max(v, positions[i]) for i, v in common.items() if i in positions}
        if not common:
            return None
    assert common
    # dict 的插入顺序就是首个状态的菜单顺序，同分取靠前位置。
    return min(common, key=common.__getitem__)


def _conflict(group: _Group, history: tuple[_Observation, ...]) -> Issue:
    summary = [" / ".join(texts)[:80] for texts, _ in history]
    paths = []
    for path in group.values():
        steps = [step.model_dump_json(exclude={"entry_context"}) for step in path.trace]
        paths.append(
            f"开局 {sorted(path.entry.hooks)} band={path.entry.erosion_band} {' → '.join(steps)}"
        )
    return Issue(
        code=E_NO_MENU_PLAN,
        severity=Severity.error,
        message=(
            f"第 {len(history)} 回合无共同保底位置；已读 {summary}；"
            f"菜单 {history[-1][1]}；冲突路径 {paths}"
        ),
        refs=[p.state.scene for p in group.values()],
        trace=list(next(iter(group.values())).trace),
        layer="RELEASE",
    )


def check_menu_plan(sc: Scenario, idx: ScenarioIndex, analysis: Analysis) -> list[Issue]:
    """逐轮细分可观察历史。只重放已选位置以恢复 visited 等显示字段，不重新建图。"""
    turns = _safe_turns(sc, analysis)
    projection = getattr(analysis, "projection", True)

    def observe(refs: Sequence[TextRef], key: LogicalKey) -> _Observation:
        return tuple(resolve_text(sc, r) for r in refs), tuple(
            (item.label, item.enabled) for item in analysis.menu(key)
        )

    openings: dict[_Observation, _Group] = {}
    for ctx, key in analysis.entry_keys:
        state = initial_state(sc, idx, ctx)
        opening = observe(render_opening(sc, idx, state), key)
        openings.setdefault(opening, {}).setdefault(state, _Path(state, ctx))

    queue: deque[tuple[_Group, tuple[_Observation, ...]]] = deque(
        (group, (opening,)) for opening, group in openings.items()
    )
    seen: set[frozenset[State]] = set()
    limit = sum(act.total_steps + 1 for act in sc.structure.acts)
    while queue:
        group, history = queue.popleft()
        keys = frozenset(group)
        if keys in seen:
            continue
        seen.add(keys)
        pos = _position(group, analysis, turns)
        if pos is None or len(history) > limit:
            return [_conflict(group, history)]

        # 每个父组单独分桶；历史不同、当前显示相同的两组不能合并。
        children: dict[_Observation, _Group] = {}
        for state, path in group.items():
            key = logical_key(state)
            action = analysis.menu(key)[pos].action
            for branch in successors(sc, idx, path.state, action, _projection=projection):
                result = branch.result
                assert result is not None  # _position 已检查真实图中此行为的全部答案叶。
                if result.state.ended is not None:
                    continue
                target = logical_key(result.state)
                observation = observe(render_turn(sc, idx, path.state, result), target)
                child = children.setdefault(observation, {})
                if result.state not in child:
                    step = TraceStep(
                        action=action,
                        answers=branch.trace,
                        entry_context=None if path.trace else path.entry,
                    )
                    child[result.state] = _Path(result.state, path.entry, (*path.trace, step))
        queue.extend((child, (*history, observation)) for observation, child in children.items())
    return []
