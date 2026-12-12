"""预编译层：把 Scenario 编译成轻量结构（C0 11；性能说明见 T-M1 任务书）。

热路径（step / menu / 文本选择）只读本模块产出的元组、闭包与整数下标，不碰 Pydantic 模型。
缓存：模块级表，键 ``id(idx)``；``weakref.finalize`` 在 idx 被回收时清理；命中时校验身份。
"""

from __future__ import annotations

import operator
import weakref
from collections.abc import Callable, Sequence
from typing import NamedTuple, Protocol

from aimud.contracts.conditions import (
    CondAll,
    CondAny,
    CondAtScene,
    CondClockCmp,
    CondFlag,
    CondHas,
    CondItemCmp,
    Condition,
    CondNot,
    CondProgressCmp,
    CondTierCmp,
    CondTrue,
)
from aimud.contracts.effects import (
    AddProgress,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GiveItem,
    GrantKnowledge,
    MoveTo,
    SetFlag,
    SetProgress,
    TakeItem,
)
from aimud.contracts.enums import (
    CmpOp,
    Direction,
    EventKind,
    Intensity,
    Outcome,
    Repeat,
    RiskLevel,
    SceneKind,
    TriggerMode,
)
from aimud.contracts.ids import RequirementTagId
from aimud.contracts.scenario import Action, Event, OutcomeBlock, Scenario
from aimud.contracts.state import ScenarioIndex
from aimud.contracts.text import TextVariant, text_slot_id

# ------------------------------------------------------------------ 状态视图与条件闭包


class StateView(Protocol):
    """条件闭包读取的只读视图：冻结 ``State`` 与 step 内的可变工作副本都满足。"""

    @property
    def scene(self) -> str: ...
    @property
    def step(self) -> int: ...
    @property
    def knowledge(self) -> int: ...
    @property
    def progress(self) -> Sequence[int]: ...
    @property
    def items(self) -> Sequence[int]: ...
    @property
    def flags(self) -> Sequence[bool]: ...
    @property
    def tiers(self) -> Sequence[int]: ...


CondFn = Callable[[StateView], bool]

_CMP: dict[CmpOp, Callable[[int, int], bool]] = {
    CmpOp.eq: operator.eq,
    CmpOp.ne: operator.ne,
    CmpOp.lt: operator.lt,
    CmpOp.le: operator.le,
    CmpOp.gt: operator.gt,
    CmpOp.ge: operator.ge,
}


def compile_condition(cond: Condition, idx: ScenarioIndex) -> CondFn:
    """C0 5.1：把条件 AST 编译为闭包（求值是全函数，不抛异常）。"""
    if isinstance(cond, CondTrue):
        return lambda s: True
    if isinstance(cond, CondAll):
        all_fs = tuple(compile_condition(a, idx) for a in cond.args)

        def _all(s: StateView) -> bool:
            for f in all_fs:  # noqa: SIM110
                if not f(s):
                    return False
            return True

        return _all
    if isinstance(cond, CondAny):
        any_fs = tuple(compile_condition(a, idx) for a in cond.args)

        def _any(s: StateView) -> bool:
            for f in any_fs:  # noqa: SIM110
                if f(s):
                    return True
            return False

        return _any
    if isinstance(cond, CondNot):
        inner = compile_condition(cond.arg, idx)
        return lambda s: not inner(s)
    if isinstance(cond, CondHas):
        bit = 1 << idx.pos(cond.k)
        return lambda s: (s.knowledge & bit) != 0
    if isinstance(cond, CondProgressCmp):
        p, v, op = idx.pos(cond.var), cond.value, _CMP[cond.cmp]
        return lambda s: op(s.progress[p], v)
    if isinstance(cond, CondItemCmp):
        p, v, op = idx.pos(cond.var), cond.value, _CMP[cond.cmp]
        return lambda s: op(s.items[p], v)
    if isinstance(cond, CondTierCmp):
        p, v, op = idx.pos(cond.var), cond.value, _CMP[cond.cmp]
        return lambda s: op(s.tiers[p], v)
    if isinstance(cond, CondFlag):
        p, fv = idx.pos(cond.var), cond.value
        return lambda s: s.flags[p] == fv
    if isinstance(cond, CondClockCmp):
        # C0 9.3：completed_ticks = min(step // steps_per_tick, ticks)
        spt, ticks, v, op = idx.steps_per_tick, idx.ticks, cond.value, _CMP[cond.cmp]
        return lambda s: op(min(s.step // spt, ticks), v)
    if isinstance(cond, CondAtScene):
        scene = cond.scene
        return lambda s: s.scene == scene
    raise TypeError(f"未知条件节点：{cond!r}")  # pragma: no cover


# ------------------------------------------------------------------ 预编译结构


class CVariants(NamedTuple):
    """变体列表：``conds[i] is None`` 表示 default（C0 7）。"""

    slot: str
    conds: tuple[CondFn | None, ...]
    texts: tuple[str, ...]


def select_compiled(cv: CVariants, s: StateView) -> int:
    """C0 7：第一个 when 成立的下标，否则 default（最后一项）的下标。"""
    conds = cv.conds
    for i in range(len(conds) - 1):
        c = conds[i]
        if c is None or c(s):
            return i
    return len(conds) - 1


# 效果操作码
OP_SET_PROGRESS = 0
OP_ADD_PROGRESS = 1
OP_GRANT = 2
OP_GIVE = 3
OP_TAKE = 4
OP_SET_FLAG = 5
OP_MOVE_TO = 6
OP_ENTER = 7
OP_EXIT = 8
OP_END = 9


class CEffect(NamedTuple):
    """通用效果槽。字段含义随 op 而定：

    set/add_progress: pos, a=值/增量, b=min, c=max；grant: a=位掩码；
    give: pos, a=count, c=max；take: pos, a=count；set_flag: pos, a=新值(0/1), b=可逆(0/1)；
    move_to: id=目标场景, a=目标是否打断, b=目标幕 order；enter: id=目标场景, a=目标是否打断；
    end: id=结局。
    """

    op: int
    id: str
    pos: int
    a: int
    b: int
    c: int


class CTag(NamedTuple):
    """一个 cost / disposition tag（C0 11.1 步骤 5）。"""

    is_disp: bool
    var: str
    pos: int
    intensity: Intensity
    direction: Direction
    sign: int  # cost 与 disposition up 为 +1；disposition down 为 -1
    n: int  # 该变量档位数
    key_prefix: str  # "cost:<var>@" 或 "disp:<var>@"


class COutcome(NamedTuple):
    effects: tuple[CEffect, ...]
    tags: tuple[CTag, ...]  # cost_tags 在前，disposition_tags 在后
    text: CVariants


class CCheck(NamedTuple):
    tag: RequirementTagId
    risk: RiskLevel
    allowed: tuple[Outcome, ...]


class CAction(NamedTuple):
    id: str
    scene: str
    visible: CondFn
    enabled: CondFn | None
    once: bool
    once_bit: int
    check: CCheck | None
    time_cost: int
    outcomes: dict[Outcome, COutcome]
    label: CVariants


class CEvent(NamedTuple):
    id: str
    conditional: bool
    when: CondFn | None
    is_once: bool
    once_bit: int
    edge_pos: int  # on_edge 事件在 edge_prev 中的下标；否则 -1
    effects: tuple[CEffect, ...]
    tags: tuple[CTag, ...]
    text: CVariants


class COverlay(NamedTuple):
    id: str
    when: CondFn
    text: str


class CScene(NamedTuple):
    id: str
    is_interrupt: bool
    act_order: int
    first_visit: CVariants
    revisit: CVariants
    actions: tuple[CAction, ...]
    overlays: tuple[COverlay, ...]


class CompiledScenario:
    """Scenario 的预编译形态。持有 sc 的强引用、idx 的弱引用（C0 11 / 任务书缓存方式）。"""

    __slots__ = (
        "actions",
        "cond_cache",
        "cond_events",
        "cross_map",
        "edge_events",
        "endings",
        "events",
        "idx_ref",
        "sc",
        "scenes",
        "tick_events",
    )

    def __init__(self, sc: Scenario, idx: ScenarioIndex) -> None:
        self.sc = sc
        self.idx_ref: weakref.ReferenceType[ScenarioIndex] = weakref.ref(idx)
        self.cond_cache: dict[int, tuple[Condition, CondFn]] = {}
        act_order = idx.act_order

        def cc(cond: Condition) -> CondFn:
            ent = self.cond_cache.get(id(cond))
            if ent is not None and ent[0] is cond:
                return ent[1]
            fn = compile_condition(cond, idx)
            self.cond_cache[id(cond)] = (cond, fn)
            return fn

        def cv(slot: str, variants: Sequence[TextVariant]) -> CVariants:
            return CVariants(
                slot,
                tuple(None if v.when is None else cc(v.when) for v in variants),
                tuple(v.text for v in variants),
            )

        scene_kind = {s.id: s.kind for s in sc.scenes}
        scene_order = {s.id: act_order[s.act] for s in sc.scenes}
        tiered_n = {t.id: len(t.tiers) for t in sc.qualities.tiered}
        self.cross_map: dict[tuple[int, int, Direction], str] = {
            (idx.pos(t.id), c.tier, c.direction): c.event
            for t in sc.qualities.tiered
            for c in t.cross_events
        }
        progress_def = {p.id: p for p in sc.qualities.progress}
        item_def = {i.id: i for i in sc.qualities.items}
        flag_def = {f.id: f for f in sc.qualities.flags}

        def ceffects(effects: Sequence[object]) -> tuple[CEffect, ...]:
            out: list[CEffect] = []
            for e in effects:
                if isinstance(e, SetProgress):
                    d = progress_def[e.var]
                    out.append(
                        CEffect(OP_SET_PROGRESS, e.var, idx.pos(e.var), e.value, d.min, d.max)
                    )
                elif isinstance(e, AddProgress):
                    d = progress_def[e.var]
                    out.append(
                        CEffect(OP_ADD_PROGRESS, e.var, idx.pos(e.var), e.delta, d.min, d.max)
                    )
                elif isinstance(e, GrantKnowledge):
                    out.append(CEffect(OP_GRANT, e.k, 0, 1 << idx.pos(e.k), 0, 0))
                elif isinstance(e, GiveItem):
                    out.append(
                        CEffect(OP_GIVE, e.var, idx.pos(e.var), e.count, 0, item_def[e.var].max)
                    )
                elif isinstance(e, TakeItem):
                    out.append(CEffect(OP_TAKE, e.var, idx.pos(e.var), e.count, 0, 0))
                elif isinstance(e, SetFlag):
                    rev = 1 if flag_def[e.var].reversible else 0
                    out.append(CEffect(OP_SET_FLAG, e.var, idx.pos(e.var), int(e.value), rev, 0))
                elif isinstance(e, MoveTo):
                    out.append(
                        CEffect(
                            OP_MOVE_TO,
                            e.scene,
                            0,
                            int(scene_kind[e.scene] == SceneKind.interrupt),
                            scene_order[e.scene],
                            0,
                        )
                    )
                elif isinstance(e, EnterInterrupt):
                    out.append(
                        CEffect(
                            OP_ENTER,
                            e.scene,
                            0,
                            int(scene_kind[e.scene] == SceneKind.interrupt),
                            0,
                            0,
                        )
                    )
                elif isinstance(e, ExitInterrupt):
                    out.append(CEffect(OP_EXIT, "", 0, 0, 0, 0))
                elif isinstance(e, EndScenario):
                    out.append(CEffect(OP_END, e.ending, 0, 0, 0, 0))
                else:  # pragma: no cover
                    raise TypeError(f"未知效果：{e!r}")
            return tuple(out)

        def ctags(block: OutcomeBlock | Event) -> tuple[CTag, ...]:
            tags: list[CTag] = []
            for c in block.cost_tags:
                tags.append(
                    CTag(
                        False,
                        c.var,
                        idx.pos(c.var),
                        c.intensity,
                        Direction.up,
                        1,
                        tiered_n[c.var],
                        f"cost:{c.var}@",
                    )
                )
            for d in block.disposition_tags:
                tags.append(
                    CTag(
                        True,
                        d.var,
                        idx.pos(d.var),
                        d.intensity,
                        d.direction,
                        1 if d.direction == Direction.up else -1,
                        tiered_n[d.var],
                        f"disp:{d.var}@",
                    )
                )
            return tuple(tags)

        def caction(scene_id: str, a: Action) -> CAction:
            once = a.repeat == Repeat.once
            chk = (
                CCheck(a.check.tag, a.check.risk, tuple(a.check.outcomes_allowed))
                if a.check is not None
                else None
            )
            outs = {
                o: COutcome(
                    ceffects(b.effects),
                    ctags(b),
                    cv(text_slot_id("outcome", a.id, o), b.text),
                )
                for o, b in a.outcomes
            }
            return CAction(
                a.id,
                scene_id,
                cc(a.visible_when),
                None if a.enabled_when is None else cc(a.enabled_when),
                once,
                (1 << idx.pos(a.id)) if once else 0,
                chk,
                a.time_cost,
                outs,
                cv(text_slot_id("label", a.id), a.label),
            )

        overlays_by_scene: dict[str, list[tuple[int, str, COverlay]]] = {}
        for ov in sc.overlays:
            overlays_by_scene.setdefault(ov.scene, []).append(
                (ov.order, ov.id, COverlay(ov.id, cc(ov.when), ov.text))
            )

        self.scenes: dict[str, CScene] = {}
        self.actions: dict[str, CAction] = {}
        for s in sc.scenes:
            acts = tuple(caction(s.id, a) for a in s.actions)
            for ca in acts:
                self.actions[ca.id] = ca
            ovs = tuple(o for _, _, o in sorted(overlays_by_scene.get(s.id, []), key=_ov_key))
            self.scenes[s.id] = CScene(
                s.id,
                s.kind == SceneKind.interrupt,
                scene_order[s.id],
                cv(text_slot_id("first_visit", s.id), s.text.first_visit),
                cv(text_slot_id("revisit", s.id), s.text.revisit),
                acts,
                ovs,
            )

        self.events: dict[str, CEvent] = {}
        for e in sc.events:
            conditional = e.kind == EventKind.conditional
            is_once = conditional and e.trigger_mode == TriggerMode.once
            is_edge = conditional and e.trigger_mode == TriggerMode.on_edge
            self.events[e.id] = CEvent(
                e.id,
                conditional,
                cc(e.when) if e.when is not None else None,
                is_once,
                (1 << idx.pos(e.id)) if is_once else 0,
                idx.pos(e.id) if is_edge else -1,
                ceffects(e.effects),
                ctags(e),
                cv(text_slot_id("event", e.id), e.text),
            )
        # C0 11.1 步骤 7.2：scan 按 events 声明顺序遍历全部 conditional 事件
        self.cond_events: tuple[CEvent, ...] = tuple(
            self.events[e.id] for e in sc.events if e.kind == EventKind.conditional
        )
        self.edge_events: tuple[CEvent, ...] = tuple(self.events[eid] for eid in idx.edge_event_ids)
        # C0 8.3：格 t（1..ticks）→ 事件 ID 列表，下标 t-1
        by_tick = {t.tick: tuple(t.events) for t in sc.clock.ticks}
        self.tick_events: tuple[tuple[str, ...], ...] = tuple(
            by_tick.get(t, ()) for t in range(1, idx.ticks + 1)
        )
        self.endings: dict[str, CVariants] = {
            e.id: cv(text_slot_id("ending", e.id), e.text) for e in sc.endings
        }

    def cond_fn(self, cond: Condition, idx: ScenarioIndex) -> CondFn:
        """取（必要时现编并缓存）条件闭包；缓存命中校验对象身份，防 id 复用。"""
        ent = self.cond_cache.get(id(cond))
        if ent is not None and ent[0] is cond:
            return ent[1]
        fn = compile_condition(cond, idx)
        self.cond_cache[id(cond)] = (cond, fn)
        return fn


def _ov_key(t: tuple[int, str, COverlay]) -> tuple[int, str]:
    return (t[0], t[1])


# ------------------------------------------------------------------ 缓存

_CACHE: dict[int, CompiledScenario] = {}


def compile_scenario(sc: Scenario, idx: ScenarioIndex) -> CompiledScenario:
    """取预编译结果；键 ``id(idx)``，命中时校验 ``sc`` 与 ``idx`` 的身份。"""
    key = id(idx)
    ent = _CACHE.get(key)
    if ent is not None and ent.sc is sc and ent.idx_ref() is idx:
        return ent
    ent = CompiledScenario(sc, idx)
    if key not in _CACHE:
        weakref.finalize(idx, _CACHE.pop, key, None)
    _CACHE[key] = ent
    return ent
