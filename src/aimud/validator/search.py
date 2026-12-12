"""V4 状态空间搜索（T-M2 内部设计第 3 节）。

BFS（FIFO，确定性）从 s0 出发，以 ``logical_key`` 去重；只通过 ``aimud.interpreter`` 的公共函数
推进与观察状态。搜索同时在线累计：文本使用、途径有效性、死代码所需的出现集合、故障。

``Graph`` 是 M2 内部的完整图；``Analysis`` 由 ``core`` 从中组装。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from aimud.contracts.analysis import Edge, PathUsage, TextUsage
from aimud.contracts.effects import EndScenario, GrantKnowledge
from aimud.contracts.enums import EndingType, Outcome
from aimud.contracts.ids import ActionId, EndingId, EventId, KnowledgeId, SceneId
from aimud.contracts.interpreter_api import MenuItem
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.scenario import Scenario, is_display
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    knowledge_mask,
    logical_key,
)
from aimud.contracts.text import TextVariant, text_slot_id
from aimud.interpreter import (
    active_overlays,
    initial_state,
    menu,
    select_variant,
    successors,
)

# ---------------------------------------------------------------- 静态查表


@dataclass(frozen=True, slots=True)
class BlockInfo:
    """行为某个结果块的静态摘要。"""

    omen: bool
    has_end: bool  # effects 含 end_scenario（结局在第 4 步产生）
    grants: tuple[tuple[KnowledgeId, int], ...]  # (知识, 该知识的位掩码)


@dataclass(frozen=True, slots=True)
class ActionInfo:
    id: ActionId
    scene: SceneId
    display: bool
    time_cost: int
    label_variants: tuple[TextVariant, ...]
    label_slot: str
    blocks: Mapping[Outcome, BlockInfo]
    # 纯展示行为 success 结果文本的变体与文本位（非展示行为为空 / 空串）
    display_text: tuple[TextVariant, ...] = ()
    display_slot: str = ""


@dataclass(frozen=True, slots=True)
class EventInfo:
    id: EventId
    omen: bool
    grants: tuple[tuple[KnowledgeId, int], ...]


@dataclass(frozen=True, slots=True)
class Tables:
    """剧本的静态查表（搜索与性质共用）。"""

    actions: Mapping[ActionId, ActionInfo]
    events: Mapping[EventId, EventInfo]
    ending_type: Mapping[EndingId, EndingType]


def _grants(effects: list[object], idx: ScenarioIndex) -> tuple[tuple[KnowledgeId, int], ...]:
    out: list[tuple[KnowledgeId, int]] = []
    seen: set[KnowledgeId] = set()
    for e in effects:
        if isinstance(e, GrantKnowledge) and e.k not in seen:
            seen.add(e.k)
            out.append((e.k, knowledge_mask(idx, (e.k,))))
    return tuple(out)


def build_tables(sc: Scenario, idx: ScenarioIndex) -> Tables:
    actions: dict[ActionId, ActionInfo] = {}
    for scene in sc.scenes:
        for a in scene.actions:
            blocks: dict[Outcome, BlockInfo] = {}
            for o, b in a.outcomes:
                blocks[o] = BlockInfo(
                    omen=b.is_doom_omen,
                    has_end=any(isinstance(e, EndScenario) for e in b.effects),
                    grants=_grants(list(b.effects), idx),
                )
            actions[a.id] = ActionInfo(
                id=a.id,
                scene=scene.id,
                display=is_display(a),
                time_cost=a.time_cost,
                label_variants=tuple(a.label),
                label_slot=text_slot_id("label", a.id),
                blocks=blocks,
                display_text=tuple(a.outcomes[0][1].text) if is_display(a) else (),
                display_slot=(
                    text_slot_id("outcome", a.id, Outcome.success) if is_display(a) else ""
                ),
            )
    events = {
        e.id: EventInfo(id=e.id, omen=e.is_doom_omen, grants=_grants(list(e.effects), idx))
        for e in sc.events
    }
    return Tables(actions, events, {ed.id: ed.type for ed in sc.endings})


def enumerate_paths(sc: Scenario, idx: ScenarioIndex) -> list[tuple[str, KnowledgeId]]:
    """全部途径 (src, K)：先按场景→行为声明顺序，再按事件声明顺序；src 内按 K 首次出现顺序。"""
    out: list[tuple[str, KnowledgeId]] = []
    for scene in sc.scenes:
        for a in scene.actions:
            seen: list[KnowledgeId] = []
            for _, b in a.outcomes:
                for e in b.effects:
                    if isinstance(e, GrantKnowledge) and e.k not in seen:
                        seen.append(e.k)
            out.extend((a.id, k) for k in seen)
    for ev in sc.events:
        seen2: list[KnowledgeId] = []
        for e in ev.effects:
            if isinstance(e, GrantKnowledge) and e.k not in seen2:
                seen2.append(e.k)
        out.extend((ev.id, k) for k in seen2)
    return out


# ---------------------------------------------------------------- 图

INFO_OMEN = 2
INFO_TIMEOUT = 1


def info_cost(info: int) -> int:
    return info >> 2


def info_omen(info: int) -> bool:
    return bool(info & INFO_OMEN)


def info_timeout(info: int) -> bool:
    return bool(info & INFO_TIMEOUT)


@dataclass(frozen=True, slots=True)
class FaultRecord:
    code: str
    action: ActionId
    refs: tuple[str, ...]
    message: str
    state: LogicalKey
    trace: ChoiceTrace


@dataclass(frozen=True, slots=True)
class BudgetExceeded:
    count: int
    budget: int


@dataclass
class Graph:
    """搜索产物（内部）。

    ``edge_info[k][i]`` 与 ``edges[k][i]`` 平行，编码为 ``time_cost << 2 | omen << 1 | timeout``：
    - omen：所选结果 ``is_doom_omen`` 或 events_fired 中任一事件 ``is_doom_omen``；
    - timeout：结局由最后一格的格事件在第 7 步产生（本步 ticks_crossed 含 ``ticks``，
      所选结果 effects 不含 end_scenario，且 ended 非空）。
    """

    sc: Scenario
    idx: ScenarioIndex
    tables: Tables
    s0: LogicalKey
    states: dict[LogicalKey, State]
    menus: dict[LogicalKey, list[MenuItem]]
    edges: dict[LogicalKey, list[Edge]]
    edge_info: dict[LogicalKey, list[int]]
    parent: dict[LogicalKey, tuple[LogicalKey, ActionId, ChoiceTrace] | None]
    faults: list[FaultRecord]
    faults_at: dict[LogicalKey, dict[ActionId, list[ChoiceTrace]]]
    fault_branch_count: int
    transition_count: int
    text_usage: list[TextUsage]
    path_usage: list[PathUsage]
    menu_seen: set[ActionId] = field(default_factory=set)
    enabled_seen: set[ActionId] = field(default_factory=set)
    meaningful: set[ActionId] = field(default_factory=set)
    events_seen: set[EventId] = field(default_factory=set)
    endings_seen: set[EndingId] = field(default_factory=set)
    scenes_seen: set[SceneId] = field(default_factory=set)

    def path_to(self, key: LogicalKey) -> list[tuple[ActionId, ChoiceTrace]]:
        """s0 到 key 的（BFS 首达）路径，每步 (行为, trace)。"""
        out: list[tuple[ActionId, ChoiceTrace]] = []
        cur: LogicalKey = key
        while True:
            p = self.parent[cur]
            if p is None:
                break
            out.append((p[1], p[2]))
            cur = p[0]
        out.reverse()
        return out


class _Acc:
    """文本使用累计：(slot, variant_index) → [状态数, 知识掩码交集, 过近似]。"""

    __slots__ = ("d",)

    def __init__(self) -> None:
        self.d: dict[tuple[str, int], list[int]] = {}

    def hit(self, slot: str, vi: int, kn: int, over: int = 0) -> None:
        k = (slot, vi)
        u = self.d.get(k)
        if u is None:
            self.d[k] = [1, kn, over]
        else:
            u[0] += 1
            u[1] &= kn
            u[2] |= over

    def finish(self, idx: ScenarioIndex) -> list[TextUsage]:
        bits = [(k, knowledge_mask(idx, (k,))) for k in idx.knowledge_ids]
        out: list[TextUsage] = []
        for (slot, vi), (cnt, m, over) in sorted(self.d.items()):
            out.append(
                TextUsage(
                    slot=slot,
                    variant_index=vi,
                    state_count=cnt,
                    min_knowledge=frozenset(k for k, b in bits if m & b),
                    first_visit_overapprox=bool(over),
                )
            )
        return out


def search(sc: Scenario, idx: ScenarioIndex, budget: int) -> Graph | BudgetExceeded:
    """V4 搜索。可达状态数超过 ``budget`` 立即返回 ``BudgetExceeded``。"""
    tables = build_tables(sc, idx)
    acts = tables.actions
    evs = tables.events
    ticks = idx.ticks
    s0 = initial_state(sc, idx)
    k0 = logical_key(s0)
    states: dict[LogicalKey, State] = {k0: s0}
    parent: dict[LogicalKey, tuple[LogicalKey, ActionId, ChoiceTrace] | None] = {k0: None}
    menus: dict[LogicalKey, list[MenuItem]] = {}
    edges: dict[LogicalKey, list[Edge]] = {}
    edge_info: dict[LogicalKey, list[int]] = {}
    faults: list[FaultRecord] = []
    faults_at: dict[LogicalKey, dict[ActionId, list[ChoiceTrace]]] = {}
    fault_seen: set[tuple[str, ActionId]] = set()
    menu_intern: dict[tuple[MenuItem, ...], list[MenuItem]] = {}
    menu_seen: set[ActionId] = set()
    enabled_seen: set[ActionId] = set()
    meaningful: set[ActionId] = set()
    events_seen: set[EventId] = set()
    endings_seen: set[EndingId] = set()
    scenes_seen: set[SceneId] = set()
    new_scene_targets: dict[LogicalKey, None] = {}
    effective: set[tuple[str, KnowledgeId]] = set()
    acc = _Acc()
    fault_branch_count = 0
    transition_count = 0
    has_overlays = bool(sc.overlays)
    endings = {ed.id: ed for ed in sc.endings}
    scene_by_id = {s.id: s for s in sc.scenes}
    single_ending = {ed.id: len(ed.text) == 1 for ed in sc.endings}

    order: list[LogicalKey] = [k0]
    pos = 0
    while pos < len(order):
        key = order[pos]
        pos += 1
        s = states[key]
        scenes_seen.add(s.scene)
        if s.ended is not None:
            endings_seen.add(s.ended)
            ed = endings[s.ended]
            vi = 0 if single_ending[s.ended] else select_variant(sc, idx, s, ed.text)
            acc.hit(text_slot_id("ending", ed.id), vi, s.knowledge)
            continue

        items = menu(sc, idx, s)
        tkey = tuple(items)
        shared = menu_intern.get(tkey)
        if shared is None:
            menu_intern[tkey] = items
            shared = items
        menus[key] = shared
        kn = s.knowledge
        for it in items:
            ai = acts[it.action]
            menu_seen.add(it.action)
            if it.enabled:
                enabled_seen.add(it.action)
            lv = ai.label_variants
            vi = 0 if len(lv) == 1 else select_variant(sc, idx, s, lv)
            acc.hit(ai.label_slot, vi, kn)
        if has_overlays:
            for oid in active_overlays(sc, idx, s):
                acc.hit(text_slot_id("overlay", oid), 0, kn)

        key_edges: list[Edge] = []
        key_info: list[int] = []
        counted: set[tuple[str, int]] = set()
        for it in items:
            if not it.enabled:
                continue
            a = it.action
            ai = acts[a]
            if ai.display:
                dt = ai.display_text
                vi = 0 if len(dt) == 1 else select_variant(sc, idx, s, dt)
                acc.hit(ai.display_slot, vi, kn)
                continue
            for br in successors(sc, idx, s, a):
                fault = br.fault
                if fault is not None:
                    fault_branch_count += 1
                    faults_at.setdefault(key, {}).setdefault(a, []).append(br.trace)
                    fk = (fault.code, a)
                    if fk not in fault_seen:
                        fault_seen.add(fk)
                        faults.append(
                            FaultRecord(
                                fault.code,
                                a,
                                tuple(fault.refs),
                                fault.message,
                                key,
                                fault.trace,
                            )
                        )
                    continue
                res = br.result
                assert res is not None
                st = res.state
                lg = res.log
                tk = logical_key(st)
                transition_count += 1
                outcome = lg.outcome
                blk = ai.blocks[outcome]
                fired = lg.events_fired
                omen = blk.omen
                for e in fired:
                    events_seen.add(e)
                    if evs[e].omen:
                        omen = True
                timeout = lg.ended is not None and not blk.has_end and ticks in lg.ticks_crossed
                key_edges.append(
                    Edge(a, outcome, br.trace, tk, tuple(fired) if fired else (), lg.ended)
                )
                key_info.append(
                    (ai.time_cost << 2)
                    | (INFO_OMEN if omen else 0)
                    | (INFO_TIMEOUT if timeout else 0)
                )
                if tk not in states:
                    states[tk] = st
                    parent[tk] = (key, a, br.trace)
                    order.append(tk)
                    if len(states) > budget:
                        return BudgetExceeded(len(states), budget)
                if lg.entered_new_scene and st.ended is None:
                    new_scene_targets[tk] = None
                if lg.action_changed:
                    meaningful.add(a)

                # ---- 文本使用：结果文本 / 事件文本（每个步前状态至多计一次）
                before = lg.knowledge_before_action
                ref = lg.rendered[0]
                ck = (ref.slot, ref.variant_index)
                after = lg.knowledge_after_action
                if ck in counted:
                    acc.d[ck][1] &= after
                else:
                    counted.add(ck)
                    acc.hit(ref.slot, ref.variant_index, after)
                for i, e in enumerate(fired):
                    ref = lg.rendered[1 + i]
                    eb = lg.event_knowledge_before[i]
                    ea = lg.event_knowledge_after[i]
                    ck = (ref.slot, ref.variant_index)
                    if ck in counted:
                        acc.d[ck][1] &= ea
                    else:
                        counted.add(ck)
                        acc.hit(ref.slot, ref.variant_index, ea)
                    for k, bit in evs[e].grants:
                        if not eb & bit:
                            effective.add((e, k))
                for k, bit in blk.grants:
                    if not before & bit:
                        effective.add((a, k))
        edges[key] = key_edges
        edge_info[key] = key_info

    # ---- 场景文本（过近似）
    for tk in new_scene_targets:
        st = states[tk]
        scene = scene_by_id[st.scene]
        fv = scene.text.first_visit
        rv = scene.text.revisit
        vi = 0 if len(fv) == 1 else select_variant(sc, idx, st, fv)
        acc.hit(text_slot_id("first_visit", scene.id), vi, st.knowledge, 1)
        vi = 0 if len(rv) == 1 else select_variant(sc, idx, st, rv)
        acc.hit(text_slot_id("revisit", scene.id), vi, st.knowledge, 1)
    if k0 not in new_scene_targets:
        scene = scene_by_id[s0.scene]
        vs = scene.text.first_visit
        vi = 0 if len(vs) == 1 else select_variant(sc, idx, s0, vs)
        acc.hit(text_slot_id("first_visit", scene.id), vi, s0.knowledge, 0)

    path_usage = [
        PathUsage(knowledge=k, src=src, effective=(src, k) in effective)
        for src, k in enumerate_paths(sc, idx)
    ]
    return Graph(
        sc=sc,
        idx=idx,
        tables=tables,
        s0=k0,
        states=states,
        menus=menus,
        edges=edges,
        edge_info=edge_info,
        parent=parent,
        faults=faults,
        faults_at=faults_at,
        fault_branch_count=fault_branch_count,
        transition_count=transition_count,
        text_usage=acc.finish(idx),
        path_usage=path_usage,
        menu_seen=menu_seen,
        enabled_seen=enabled_seen,
        meaningful=meaningful,
        events_seen=events_seen,
        endings_seen=endings_seen,
        scenes_seen=scenes_seen,
    )
