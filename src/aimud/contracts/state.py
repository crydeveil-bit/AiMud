"""状态与索引（C0 第 9 节，实现按 D9）。

热路径函数只做字典查表与位运算；任何模块不得自行解读位掩码。
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import rfc8785

from aimud.contracts.entry import EntryContext as EntryContext
from aimud.contracts.entry import entry_contexts as entry_contexts
from aimud.contracts.enums import EventKind, Repeat, TriggerMode
from aimud.contracts.ids import (
    ActId,
    ActionId,
    EndingId,
    EventId,
    HookId,
    ItemId,
    KnowledgeId,
    SceneId,
    local_scene_slug,
)
from aimud.contracts.scenario import RunnableScenario as RunnableScenario
from aimud.contracts.scenario import TimeModel


@dataclass(frozen=True)
class ScenarioIndex:
    """索引在其生命周期内强引用剧本。

    除 act_ids 外元组按声明顺序。``pos`` 把 ID 映射到其元组下标。"""

    knowledge_ids: tuple[KnowledgeId, ...]
    progress_ids: tuple[str, ...]
    item_ids: tuple[str, ...]
    flag_ids: tuple[str, ...]
    tiered_ids: tuple[str, ...]
    once_action_ids: tuple[ActionId, ...]
    once_event_ids: tuple[EventId, ...]
    edge_event_ids: tuple[EventId, ...]
    scene_ids: tuple[SceneId, ...]
    scenario: RunnableScenario = field(repr=False, compare=False)
    act_ids: tuple[ActId, ...]
    owner_act: Mapping[str, ActId | None]
    act_time: Mapping[ActId, TimeModel]
    exportable_item_ids: tuple[ItemId, ...]
    hook_ids: tuple[HookId, ...]
    scene_act: Mapping[SceneId, ActId]
    act_order: Mapping[ActId, int]
    _pos: Mapping[str, int] = field(repr=False, compare=False)

    def pos(self, id_: str) -> int:
        """ID 在其对应元组中的下标；未知 ID 抛 ``KeyError``。"""
        return self._pos[id_]


def build_index(sc: RunnableScenario) -> ScenarioIndex:
    """构造索引。假定剧本已通过 V3；同一 ID 重复出现抛 ``ValueError``。"""
    q = sc.qualities
    knowledge_ids = tuple(k.id for k in q.knowledge)
    progress_ids = tuple(p.id for p in q.progress)
    item_ids = tuple(i.id for i in q.items)
    flag_ids = tuple(f.id for f in q.flags)
    tiered_ids = tuple(t.id for t in q.tiered)
    once_action_ids = tuple(a.id for s in sc.scenes for a in s.actions if a.repeat == Repeat.once)
    once_event_ids = tuple(
        e.id
        for e in sc.events
        if e.kind == EventKind.conditional and e.trigger_mode == TriggerMode.once
    )
    edge_event_ids = tuple(
        e.id
        for e in sc.events
        if e.kind == EventKind.conditional and e.trigger_mode == TriggerMode.on_edge
    )
    scene_ids = tuple(s.id for s in sc.scenes)

    acts = sorted(sc.structure.acts, key=lambda a: a.order)
    hooks = tuple(h.id for h in sc.structure.entry_hooks)
    pos: dict[str, int] = {}
    for group in (
        knowledge_ids,
        progress_ids,
        item_ids,
        flag_ids,
        tiered_ids,
        once_action_ids,
        once_event_ids,
        edge_event_ids,
        scene_ids,
        hooks,
        tuple(a.id for a in acts),
    ):
        for i, id_ in enumerate(group):
            if id_ in pos:
                raise ValueError(f"重复的 ID：{id_}")
            pos[id_] = i

    scene_act = {s.id: s.act for s in sc.scenes}
    owners: dict[str, ActId | None] = {}
    for var in (*q.knowledge, *q.progress, *q.items, *q.flags, *q.tiered, *sc.events):
        slug = local_scene_slug(var.id)
        owners[var.id] = scene_act[f"SC_{slug}"] if slug else var.act
    for act in acts:
        for tick in act.clock.ticks:
            for event in tick.events:
                owners[event] = act.id

    return ScenarioIndex(
        knowledge_ids=knowledge_ids,
        progress_ids=progress_ids,
        item_ids=item_ids,
        flag_ids=flag_ids,
        tiered_ids=tiered_ids,
        once_action_ids=once_action_ids,
        once_event_ids=once_event_ids,
        edge_event_ids=edge_event_ids,
        scene_ids=scene_ids,
        scenario=sc,
        act_ids=tuple(a.id for a in acts),
        owner_act=owners,
        act_time={a.id: a.time for a in acts},
        hook_ids=hooks,
        exportable_item_ids=tuple(i.id for i in q.items if i.exportable),
        scene_act=scene_act,
        act_order={a.id: a.order for a in sc.structure.acts},
        _pos=pos,
    )


@dataclass(frozen=True, slots=True)
class State:
    """解释器状态。前 12 个字段是逻辑状态，其余四个字段仅供显示。"""

    # —— 逻辑状态 ——
    scene: SceneId
    return_scene: SceneId | None
    step: int
    knowledge: int  # 位掩码，第 i 位 ⇔ index.knowledge_ids[i] 已持有
    progress: tuple[int, ...]  # 按 index.progress_ids
    items: tuple[int, ...]
    flags: tuple[bool, ...]
    tiers: tuple[int, ...]
    used: int  # 位掩码，按 index.once_action_ids
    fired: int  # 位掩码，按 index.once_event_ids
    edge_prev: tuple[bool, ...]  # 按 index.edge_event_ids
    ended: EndingId | None
    # —— 显示状态 ——
    visited: int  # 位掩码，按 index.scene_ids
    seen_knowledge: int = 0
    export_bank: tuple[int, ...] = ()
    hook_spent: int = 0


LogicalKey = tuple[Any, ...]
"""全部逻辑状态字段（不含四个显示字段）按声明顺序组成的可哈希元组。"""


def logical_key(s: State) -> LogicalKey:
    """状态身份：逻辑状态字段元组（掩码直接取整数）。"""
    return (
        s.scene,
        s.return_scene,
        s.step,
        s.knowledge,
        s.progress,
        s.items,
        s.flags,
        s.tiers,
        s.used,
        s.fired,
        s.edge_prev,
        s.ended,
    )


def _mask_to_ids(mask: int, ids: tuple[str, ...]) -> list[str]:
    return sorted(id_ for i, id_ in enumerate(ids) if (mask >> i) & 1)


def logical_key_bytes(idx: ScenarioIndex, s: State) -> bytes:
    """持久化 / 跨语言比对用：掩码展开为排序 ID 列表，再做 RFC 8785 规范化 JSON 编码。"""
    obj = {
        "scene": s.scene,
        "return_scene": s.return_scene,
        "step": s.step,
        "knowledge": _mask_to_ids(s.knowledge, idx.knowledge_ids),
        "progress": dict(zip(idx.progress_ids, s.progress, strict=True)),
        "items": dict(zip(idx.item_ids, s.items, strict=True)),
        "flags": dict(zip(idx.flag_ids, s.flags, strict=True)),
        "tiers": dict(zip(idx.tiered_ids, s.tiers, strict=True)),
        "used": _mask_to_ids(s.used, idx.once_action_ids),
        "fired": _mask_to_ids(s.fired, idx.once_event_ids),
        "edge_prev": dict(zip(idx.edge_event_ids, s.edge_prev, strict=True)),
        "ended": s.ended,
    }
    return rfc8785.dumps(obj)


# ------------------------------------------------------------ 位掩码辅助


def has_knowledge(idx: ScenarioIndex, s: State, k: KnowledgeId) -> bool:
    return (s.knowledge >> idx._pos[k]) & 1 == 1


def knowledge_set(idx: ScenarioIndex, s: State) -> frozenset[KnowledgeId]:
    mask = s.knowledge
    return frozenset(id_ for i, id_ in enumerate(idx.knowledge_ids) if (mask >> i) & 1)


def knowledge_mask(idx: ScenarioIndex, ks: Iterable[KnowledgeId]) -> int:
    mask = 0
    for k in ks:
        mask |= 1 << idx._pos[k]
    return mask


def is_used(idx: ScenarioIndex, s: State, a: ActionId) -> bool:
    return (s.used >> idx._pos[a]) & 1 == 1


def is_fired(idx: ScenarioIndex, s: State, e: EventId) -> bool:
    return (s.fired >> idx._pos[e]) & 1 == 1


def is_visited(idx: ScenarioIndex, s: State, sc: SceneId) -> bool:
    return (s.visited >> idx._pos[sc]) & 1 == 1


def get_progress(idx: ScenarioIndex, s: State, var: str) -> int:
    return s.progress[idx._pos[var]]


def get_item(idx: ScenarioIndex, s: State, var: str) -> int:
    return s.items[idx._pos[var]]


def get_flag(idx: ScenarioIndex, s: State, var: str) -> bool:
    return s.flags[idx._pos[var]]


def get_tier(idx: ScenarioIndex, s: State, var: str) -> int:
    return s.tiers[idx._pos[var]]


# ------------------------------------------------------------ 派生量


def is_terminal(s: State) -> bool:
    return s.ended is not None


def completed_ticks(idx: ScenarioIndex, s: State) -> int:
    """已完成的格数：``min(step // steps_per_tick, ticks)``。"""
    time = idx.act_time[cur_act(idx, s)]
    return min(s.step // time.steps_per_tick, time.ticks)


def cur_act(idx: ScenarioIndex, s: State) -> ActId:
    """当前幕：打断中取返回点所在的幕，否则取当前场景所在的幕。"""
    scene = s.return_scene if s.return_scene is not None else s.scene
    return idx.scene_act[scene]


def seen_knowledge_set(idx: ScenarioIndex, s: State) -> frozenset[KnowledgeId]:
    return frozenset(_mask_to_ids(s.seen_knowledge, idx.knowledge_ids))


def get_export_bank(idx: ScenarioIndex, s: State, item: ItemId) -> int:
    return s.export_bank[idx.exportable_item_ids.index(item)]


def is_hook_spent(idx: ScenarioIndex, s: State, hook: HookId) -> bool:
    return bool(s.hook_spent & (1 << idx.pos(hook)))
