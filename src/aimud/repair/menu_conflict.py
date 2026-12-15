"""把菜单保底反例中的一条见证扩回同一可观察历史的冲突组。"""

from collections.abc import Sequence
from dataclasses import dataclass

from aimud.contracts.analysis import Analysis
from aimud.contracts.issues import Issue
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import State, build_index, logical_key
from aimud.contracts.text import TextRef
from aimud.interpreter import (
    initial_state,
    render_opening,
    render_turn,
    resolve_text,
    select_variant,
    successors,
)
from aimud.validator.menu_plan import _costs, _Group, _Observation, _Path, _position, _safe_turns

type Slot = tuple[str, int]
type _History = tuple[tuple[Slot, ...], ...]


@dataclass(frozen=True)
class MenuConflict:
    histories: list[dict[str, object]]
    slots: frozenset[Slot]


def explain_menu(sc: Scenario, analysis: Analysis, issue: Issue) -> MenuConflict | None:
    """只跟随 M2 报出的第一条路径。复用 M1 后继与 M2 最坏代价、同分规则。

    文字能改变观察分组，不能改变某一状态下的安全位置。即使将有不同可写槽的
    路径全部分开，若仍有组没有共同位置，禁止 T。最终是否通过仍由 M2 冷验。
    """
    if issue.trace is None:
        return None
    idx = build_index(sc)
    turns = _safe_turns(sc, analysis)
    labels = {a.id: a.label for scene in sc.scenes for a in scene.actions}
    projection = getattr(analysis, "projection", True)
    type Bucket = dict[State, tuple[_Path, _History]]

    def observe(state: State, refs: Sequence[TextRef]) -> tuple[_Observation, tuple[Slot, ...]]:
        items = analysis.menu(logical_key(state))
        observed = (
            tuple(resolve_text(sc, r) for r in refs),
            tuple((item.label, item.enabled) for item in items),
        )
        slots = [(r.slot, r.variant_index) for r in refs]
        slots.extend(
            (item.action + "/label", select_variant(sc, idx, state, labels[item.action]))
            for item in items
        )
        return observed, tuple(slots)

    openings: dict[_Observation, Bucket] = {}
    current: State | None = None
    for ctx, _ in analysis.entry_keys:
        state = initial_state(sc, idx, ctx)
        opening, slots = observe(state, render_opening(sc, idx, state))
        openings.setdefault(opening, {}).setdefault(state, (_Path(state, ctx), (slots,)))
        if issue.trace and issue.trace[0].entry_context == ctx:
            current = state

    def position(bucket: Bucket) -> int | None:
        group: _Group = {k: path for k, (path, _) in bucket.items()}
        return _position(group, analysis, turns)

    if not issue.trace:
        current = next((next(iter(g)) for g in openings.values() if position(g) is None), None)
    if current is None:
        return None
    start = next(obs for obs, g in openings.items() if current in g)
    group = openings[start]
    observations = [start]
    selections: list[int] = []
    for step in issue.trace:
        if not group or (pos := position(group)) is None:
            return None
        selections.append(pos + 1)
        children: dict[_Observation, Bucket] = {}
        chosen = None
        for key, (path, history) in group.items():
            action = analysis.menu(logical_key(key))[pos].action
            for branch in successors(sc, idx, path.state, action, _projection=projection):
                result = branch.result
                if result is None or result.state.ended is not None:
                    continue
                target = result.state
                observation, slots = observe(result.state, render_turn(sc, idx, path.state, result))
                child = children.setdefault(observation, {})
                child.setdefault(target, (_Path(result.state, path.entry), (*history, slots)))
                if current == key and step.action == action and step.answers == branch.trace:
                    chosen = child, target, observation
        if chosen is None:
            return None
        group, current, observation = chosen
        observations.append(observation)
    if (
        len(group) < 2
        or position(group) is not None
        or issue.refs != [path.state.scene for path, _ in group.values()]
    ):
        return None

    # 每条路径都已用同样的菜单位置推进。只允许修改真正命中且对应不同
    # 槽/变体的位置；同一槽同一变体不能靠角色状态、隐藏编号或空格制造区别。
    sampled = {(u.slot, u.variant_index) for u in analysis.text_usage if u.state_count}
    rows: list[dict[str, object]] = []
    common: dict[_History, set[int]] = {}
    histories = [h for _, h in group.values()]
    differing = {
        slot
        for screen in zip(*histories, strict=True)
        for column in zip(*screen, strict=True)
        if len(set(column)) > 1
        for slot in column
        if slot in sampled
    }
    if not differing:
        return None
    for key, (path, history) in group.items():
        costs = _costs(analysis.edges(logical_key(key)), turns)
        safe = {
            i: costs[item.action] + 1
            for i, item in enumerate(analysis.menu(logical_key(key)), 1)
            if item.enabled and item.action in costs
        }
        signature = tuple(
            tuple(slot if slot in differing else ("", 0) for slot in screen) for screen in history
        )
        common.setdefault(signature, set(safe)).intersection_update(safe)
        if not common[signature]:
            return None
        rows.append(
            {
                "scene": path.state.scene,
                "observed_slots": history,
                "observations": observations,
                "chosen_positions": selections,
                "safe_positions_worst_turns": safe,
            }
        )
    return MenuConflict(rows, frozenset(differing))
