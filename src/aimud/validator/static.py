"""核心 V3 静态检查（C0 第 12.1 节 V3 表中的非插件码）。

``static_checks(sc, scale)`` 一次收集全部问题，不遇错即停；任何检查都不因坏输入（ID 重复、
引用缺失）抛异常。输出顺序 = 各检查函数的固定调用顺序，函数内按声明顺序。

不检查的码（归插件）：``E_CONCLUSION_CYCLE``、``E_CP_*``；调查原型数据里的引用也由插件检查。
"""

from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from aimud.contracts import issues as codes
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
    knowledge_polarity,
)
from aimud.contracts.config import ScaleConfig
from aimud.contracts.effects import (
    AddProgress,
    Effect,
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
from aimud.contracts.enums import EndingType, EventKind, Repeat, SceneKind, Severity
from aimud.contracts.ids import local_scene_slug, scene_slug
from aimud.contracts.issues import Issue
from aimud.contracts.scenario import (
    Action,
    CostTag,
    DispositionTag,
    Event,
    OutcomeBlock,
    Scenario,
    is_display,
)
from aimud.contracts.state import build_index
from aimud.contracts.text import TextVariant
from aimud.interpreter import eval_condition, initial_state

# 引用种类
_K_KNOWLEDGE = "knowledge"
_K_PROGRESS = "progress"
_K_ITEM = "item"
_K_FLAG = "flag"
_K_TIERED = "tiered"
_K_SCENE = "scene"
_K_EVENT = "event"
_K_ENDING = "ending"
_K_ACT = "act"
_K_FACT = "fact"
_K_ENTITY = "entity"
_K_TIME = "time_point"

_SCOPED_KINDS = frozenset({_K_KNOWLEDGE, _K_PROGRESS, _K_FLAG})


def _issue(code: str, message: str, refs: Iterable[str] = (), *, warning: bool = False) -> Issue:
    return Issue(
        code=code,
        severity=Severity.warning if warning else Severity.error,
        message=message,
        refs=list(refs),
        trace=None,
        layer="V3",
    )


# ---------------------------------------------------------------- 遍历辅助


def _cond_nodes(cond: Condition) -> Iterator[Condition]:
    """前序遍历条件节点（args 按声明顺序）。"""
    yield cond
    if isinstance(cond, CondAll | CondAny):
        for a in cond.args:
            yield from _cond_nodes(a)
    elif isinstance(cond, CondNot):
        yield from _cond_nodes(cond.arg)


def _variant_conds(variants: Iterable[TextVariant]) -> Iterator[Condition]:
    for v in variants:
        if v.when is not None:
            yield v.when


@dataclass(frozen=True)
class _Ref:
    """一处引用：种类、被引用的 ID、持有者描述、持有者所在的场景 slug（None = 全局上下文）。"""

    kind: str
    id: str
    owner: str
    ctx: str | None


def _cond_refs(cond: Condition, owner: str, ctx: str | None) -> Iterator[_Ref]:
    for n in _cond_nodes(cond):
        if isinstance(n, CondHas):
            yield _Ref(_K_KNOWLEDGE, n.k, owner, ctx)
        elif isinstance(n, CondProgressCmp):
            yield _Ref(_K_PROGRESS, n.var, owner, ctx)
        elif isinstance(n, CondItemCmp):
            yield _Ref(_K_ITEM, n.var, owner, ctx)
        elif isinstance(n, CondTierCmp):
            yield _Ref(_K_TIERED, n.var, owner, ctx)
        elif isinstance(n, CondFlag):
            yield _Ref(_K_FLAG, n.var, owner, ctx)
        elif isinstance(n, CondAtScene):
            yield _Ref(_K_SCENE, n.scene, owner, ctx)
        elif isinstance(n, CondTrue | CondClockCmp | CondAll | CondAny | CondNot):
            continue


def _effect_refs(effects: Iterable[Effect], owner: str, ctx: str | None) -> Iterator[_Ref]:
    for e in effects:
        if isinstance(e, SetProgress | AddProgress):
            yield _Ref(_K_PROGRESS, e.var, owner, ctx)
        elif isinstance(e, GrantKnowledge):
            yield _Ref(_K_KNOWLEDGE, e.k, owner, ctx)
        elif isinstance(e, GiveItem | TakeItem):
            yield _Ref(_K_ITEM, e.var, owner, ctx)
        elif isinstance(e, SetFlag):
            yield _Ref(_K_FLAG, e.var, owner, ctx)
        elif isinstance(e, MoveTo | EnterInterrupt):
            yield _Ref(_K_SCENE, e.scene, owner, ctx)
        elif isinstance(e, EndScenario):
            yield _Ref(_K_ENDING, e.ending, owner, ctx)
        elif isinstance(e, ExitInterrupt):
            continue


def _tag_refs(
    cost_tags: Iterable[CostTag], disp_tags: Iterable[DispositionTag], owner: str, ctx: str | None
) -> Iterator[_Ref]:
    for c in cost_tags:
        yield _Ref(_K_TIERED, c.var, owner, ctx)
    for d in disp_tags:
        yield _Ref(_K_TIERED, d.var, owner, ctx)


def _block_refs(block: OutcomeBlock, owner: str, ctx: str | None) -> Iterator[_Ref]:
    yield from _effect_refs(block.effects, owner, ctx)
    yield from _tag_refs(block.cost_tags, block.disposition_tags, owner, ctx)
    for c in _variant_conds(block.text):
        yield from _cond_refs(c, owner, ctx)


def _action_refs(action: Action, ctx: str | None) -> Iterator[_Ref]:
    owner = action.id
    yield from _cond_refs(action.visible_when, owner, ctx)
    if action.enabled_when is not None:
        yield from _cond_refs(action.enabled_when, owner, ctx)
    for c in _variant_conds(action.label):
        yield from _cond_refs(c, owner, ctx)
    for _, block in action.outcomes:
        yield from _block_refs(block, owner, ctx)


def _event_refs(ev: Event) -> Iterator[_Ref]:
    ctx = local_scene_slug(ev.id)
    owner = ev.id
    if ev.when is not None:
        yield from _cond_refs(ev.when, owner, ctx)
    yield from _effect_refs(ev.effects, owner, ctx)
    yield from _tag_refs(ev.cost_tags, ev.disposition_tags, owner, ctx)
    for c in _variant_conds(ev.text):
        yield from _cond_refs(c, owner, ctx)


def _all_refs(sc: Scenario) -> Iterator[_Ref]:
    """全剧本的引用（真相内部引用除外，那些没有局部作用域问题）。"""
    st = sc.structure
    yield _Ref(_K_SCENE, st.start_scene, "structure.start_scene", None)
    for p in st.progress_spines:
        yield _Ref(_K_PROGRESS, p, "structure.progress_spines", None)
    for scene in sc.scenes:
        ctx = scene_slug(scene.id)
        yield _Ref(_K_ACT, scene.act, scene.id, ctx)
        for c in _variant_conds(scene.text.first_visit):
            yield from _cond_refs(c, scene.id, ctx)
        for c in _variant_conds(scene.text.revisit):
            yield from _cond_refs(c, scene.id, ctx)
        for action in scene.actions:
            yield from _action_refs(action, ctx)
    for ev in sc.events:
        yield from _event_refs(ev)
    for ov in sc.overlays:
        yield _Ref(_K_SCENE, ov.scene, ov.id, None)
        yield from _cond_refs(ov.when, ov.id, scene_slug(ov.scene))
    for ed in sc.endings:
        for c in _variant_conds(ed.text):
            yield from _cond_refs(c, ed.id, None)
    for cell in sc.clock.ticks:
        for e in cell.events:
            yield _Ref(_K_EVENT, e, f"clock.ticks[{cell.tick}]", None)
    for t in sc.qualities.tiered:
        for cd in t.cross_events:
            yield _Ref(_K_EVENT, cd.event, t.id, None)


# ---------------------------------------------------------------- 定义集合


@dataclass(frozen=True)
class _Defined:
    by_kind: dict[str, frozenset[str]]

    def has(self, kind: str, id_: str) -> bool:
        return id_ in self.by_kind[kind]


def _defined(sc: Scenario) -> _Defined:
    q = sc.qualities
    return _Defined(
        {
            _K_KNOWLEDGE: frozenset(k.id for k in q.knowledge),
            _K_PROGRESS: frozenset(p.id for p in q.progress),
            _K_ITEM: frozenset(i.id for i in q.items),
            _K_FLAG: frozenset(f.id for f in q.flags),
            _K_TIERED: frozenset(t.id for t in q.tiered),
            _K_SCENE: frozenset(s.id for s in sc.scenes),
            _K_EVENT: frozenset(e.id for e in sc.events),
            _K_ENDING: frozenset(e.id for e in sc.endings),
            _K_ACT: frozenset(a.id for a in sc.structure.acts),
            _K_FACT: frozenset(f.id for f in sc.truth.facts),
            _K_ENTITY: frozenset(e.id for e in sc.truth.entities),
            _K_TIME: frozenset(p.id for p in sc.truth.timeline.points),
        }
    )


def _all_defined_ids(sc: Scenario) -> list[str]:
    """剧本中定义的全部 ID（含重复项），按固定顺序。"""
    q = sc.qualities
    data = sc.structure.archetype_data
    out: list[str] = []
    out += [e.id for e in sc.truth.entities]
    out += [p.id for p in sc.truth.timeline.points]
    out += [f.id for f in sc.truth.facts]
    out += [x.id for x in sc.truth.laws]
    out += [x.id for x in sc.truth.twists]
    out += [x.id for x in q.knowledge]
    out += [x.id for x in q.progress]
    out += [x.id for x in q.items]
    out += [x.id for x in q.flags]
    out += [x.id for x in q.tiered]
    out += [a.id for a in sc.structure.acts]
    out += [s.id for s in sc.scenes]
    out += [a.id for s in sc.scenes for a in s.actions]
    out += [e.id for e in sc.events]
    out += [e.id for e in sc.endings]
    out += [o.id for o in sc.overlays]
    out += [c.id for c in data.conclusions]
    out += [c.id for c in data.choice_points]
    return out


# ---------------------------------------------------------------- 各项检查


def _check_id_dup(sc: Scenario) -> list[Issue]:
    counts = Counter(_all_defined_ids(sc))
    return [
        _issue(codes.E_ID_DUP, f"ID 重复定义 {n} 次：{i}", [i]) for i, n in counts.items() if n > 1
    ]


def _truth_refs(sc: Scenario, d: _Defined) -> list[Issue]:
    out: list[Issue] = []
    t = sc.truth
    for f in t.facts:
        if not d.has(_K_ENTITY, f.entity):
            out.append(
                _issue(
                    codes.E_REF_MISSING,
                    f"事实 {f.id} 引用了不存在的实体 {f.entity}",
                    [f.id, f.entity],
                )
            )
        if f.time is not None and not d.has(_K_TIME, f.time):
            out.append(
                _issue(
                    codes.E_REF_MISSING,
                    f"事实 {f.id} 引用了不存在的时间点 {f.time}",
                    [f.id, f.time],
                )
            )
    for a, b in t.timeline.before:
        for p in (a, b):
            if not d.has(_K_TIME, p):
                out.append(
                    _issue(codes.E_REF_MISSING, f"timeline.before 引用了不存在的时间点 {p}", [p])
                )
    for tw in t.twists:
        for f_id in tw.reinterprets:
            if not d.has(_K_FACT, f_id):
                out.append(
                    _issue(
                        codes.E_REF_MISSING,
                        f"反转 {tw.id} 引用了不存在的事实 {f_id}",
                        [tw.id, f_id],
                    )
                )
    for k in sc.qualities.knowledge:
        for f_id in k.fact_refs:
            if not d.has(_K_FACT, f_id):
                out.append(
                    _issue(
                        codes.E_REF_MISSING, f"知识 {k.id} 引用了不存在的事实 {f_id}", [k.id, f_id]
                    )
                )
    return out


def _check_ref_missing(sc: Scenario, d: _Defined) -> list[Issue]:
    out: list[Issue] = _truth_refs(sc, d)
    seen: set[tuple[str, str, str]] = set()
    for r in _all_refs(sc):
        if d.has(r.kind, r.id):
            continue
        key = (r.kind, r.id, r.owner)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            _issue(codes.E_REF_MISSING, f"{r.owner} 引用了不存在的{r.kind} {r.id}", [r.owner, r.id])
        )
    return out


def _check_local_scope(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []
    scene_ids = {s.id for s in sc.scenes}
    q = sc.qualities

    # 行为 ID 的场景 slug = 所属场景 slug
    for scene in sc.scenes:
        for a in scene.actions:
            if local_scene_slug(a.id) != scene_slug(scene.id):
                out.append(
                    _issue(
                        codes.E_LOCAL_SCOPE,
                        f"行为 {a.id} 的场景 slug 与所属场景 {scene.id} 不一致",
                        [a.id, scene.id],
                    )
                )

    # 局部 ID 的场景 slug 必须对应存在的场景
    local_defs: list[str] = []
    local_defs += [k.id for k in q.knowledge]
    local_defs += [p.id for p in q.progress]
    local_defs += [f.id for f in q.flags]
    local_defs += [e.id for e in sc.events]
    local_defs += [o.id for o in sc.overlays]
    for i in local_defs:
        slug = local_scene_slug(i)
        if slug is not None and f"SC_{slug}" not in scene_ids:
            out.append(_issue(codes.E_LOCAL_SCOPE, f"局部 ID {i} 对应的场景 SC_{slug} 不存在", [i]))

    # 局部叠加段落的 scene 必须是其 slug 场景
    for o in sc.overlays:
        slug = local_scene_slug(o.id)
        if slug is not None and o.scene != f"SC_{slug}":
            out.append(
                _issue(
                    codes.E_LOCAL_SCOPE,
                    f"局部叠加段落 {o.id} 的 scene 必须是 SC_{slug}，实际为 {o.scene}",
                    [o.id, o.scene],
                )
            )

    # 局部变量只能被所属场景引用 / 修改
    seen: set[tuple[str, str]] = set()
    for r in _all_refs(sc):
        if r.kind not in _SCOPED_KINDS:
            continue
        slug = local_scene_slug(r.id)
        if slug is None or slug == r.ctx:
            continue
        if (r.owner, r.id) in seen:
            continue
        seen.add((r.owner, r.id))
        out.append(
            _issue(
                codes.E_LOCAL_SCOPE,
                f"{r.owner} 越界引用了场景局部变量 {r.id}（只允许场景 {slug} 内引用）",
                [r.owner, r.id],
            )
        )
    return out


def _check_local_event_scope(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []
    for ev in sc.events:
        slug = local_scene_slug(ev.id)
        if slug is None:
            continue
        if ev.kind != EventKind.conditional:
            out.append(
                _issue(
                    codes.E_LOCAL_EVENT_SCOPE,
                    f"局部事件 {ev.id} 的 kind 必须为 conditional",
                    [ev.id],
                )
            )
            continue
        scene_id = f"SC_{slug}"
        ok = isinstance(ev.when, CondAll) and any(
            isinstance(a, CondAtScene) and a.scene == scene_id for a in ev.when.args
        )
        if not ok:
            out.append(
                _issue(
                    codes.E_LOCAL_EVENT_SCOPE,
                    f"局部事件 {ev.id} 的 when 必须是 all，且直接子项含 at_scene({scene_id})",
                    [ev.id],
                )
            )
    return out


def _check_timeline_cycle(sc: Scenario) -> list[Issue]:
    edges = list(sc.truth.timeline.before)
    nodes = {p for e in edges for p in e}
    # 反复剥掉入度为 0 与出度为 0 的节点，剩下的就是环上（或环间）的节点
    live = set(nodes)
    changed = True
    while changed:
        changed = False
        for n in sorted(live):
            has_in = any(b == n and a in live for a, b in edges)
            has_out = any(a == n and b in live for a, b in edges)
            if not has_in or not has_out:
                live.discard(n)
                changed = True
    if not live:
        return []
    return [
        _issue(
            codes.E_TIMELINE_CYCLE,
            "timeline.before 存在环：" + "、".join(sorted(live)),
            sorted(live),
        )
    ]


def _check_fact_conflict(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []
    groups: dict[tuple[str, str, str | None], list[tuple[str, str]]] = {}
    for f in sc.truth.facts:
        groups.setdefault((f.entity, f.attr, f.time), []).append((f.id, f.value))
    for (entity, attr, time), items in groups.items():
        if len({v for _, v in items}) > 1:
            out.append(
                _issue(
                    codes.E_FACT_CONFLICT,
                    f"同一 (实体 {entity}, attr {attr}, 时间 {time}) 有多个不同的 value",
                    [i for i, _ in items],
                )
            )
    return out


def _check_tier_event_ref(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []
    ev_by_id = {e.id: e for e in sc.events}
    refs: Counter[str] = Counter()
    for t in sc.qualities.tiered:
        for cd in t.cross_events:
            refs[cd.event] += 1
            ev = ev_by_id.get(cd.event)
            if ev is not None and ev.kind != EventKind.tier_cross:
                out.append(
                    _issue(
                        codes.E_TIER_EVENT_REF,
                        f"{t.id} 的跨档事件 {cd.event} 不是 tier_cross 事件",
                        [t.id, cd.event],
                    )
                )
    for ev in sc.events:
        if ev.kind == EventKind.tier_cross and refs[ev.id] != 1:
            out.append(
                _issue(
                    codes.E_TIER_EVENT_REF,
                    f"tier_cross 事件 {ev.id} 必须恰好被一个 TierCrossDef 引用，"
                    f"实际 {refs[ev.id]} 次",
                    [ev.id],
                )
            )
    return out


def _check_clock(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []
    cells = sc.clock.ticks
    ev_by_id = {e.id: e for e in sc.events}
    end_by_id = {e.id: e for e in sc.endings}

    # E_CLOCK_KEYS
    if [c.tick for c in cells] != list(range(1, sc.time.ticks + 1)):
        out.append(
            _issue(
                codes.E_CLOCK_KEYS,
                f"clock.ticks 的 tick 必须恰好为升序 1..{sc.time.ticks}",
                [],
            )
        )
    placed: Counter[str] = Counter(e for c in cells for e in c.events)
    for ev in sc.events:
        if ev.kind == EventKind.tick and placed[ev.id] != 1:
            out.append(
                _issue(
                    codes.E_CLOCK_KEYS,
                    f"tick 事件 {ev.id} 必须恰好出现在时钟中一次，实际 {placed[ev.id]} 次",
                    [ev.id],
                )
            )
    for c in cells:
        for e in c.events:
            cell_ev = ev_by_id.get(e)
            if cell_ev is not None and cell_ev.kind != EventKind.tick:
                out.append(
                    _issue(
                        codes.E_CLOCK_KEYS,
                        f"时钟格 {c.tick} 中的事件 {e} 不是 tick 事件",
                        [e],
                    )
                )

    # E_CLOCK_END_UNBOUND
    last_events = [ev_by_id[e] for e in (cells[-1].events if cells else []) if e in ev_by_id]
    bound = any(
        isinstance(eff, EndScenario)
        and eff.ending in end_by_id
        and end_by_id[eff.ending].type == EndingType.fail
        for ev in last_events
        for eff in ev.effects
    )
    if not bound:
        out.append(
            _issue(
                codes.E_CLOCK_END_UNBOUND,
                "最后一格中必须至少有一个事件的 effects 含 end_scenario 且所指结局类型为 fail",
                [],
            )
        )

    # E_TIMEOUT_OMEN_MISSING
    need = 2 if sc.time.ticks >= 2 else 1
    for k in range(need):
        pos = len(cells) - need + k
        cell_events = (
            [ev_by_id[e] for e in cells[pos].events if e in ev_by_id]
            if 0 <= pos < len(cells)
            else []
        )
        if not any(ev.is_doom_omen for ev in cell_events):
            label = f"{cells[pos].tick}" if 0 <= pos < len(cells) else "缺失"
            out.append(
                _issue(
                    codes.E_TIMEOUT_OMEN_MISSING,
                    f"时钟格（{label}）缺少 is_doom_omen 的事件",
                    [] if not (0 <= pos < len(cells)) else list(cells[pos].events),
                )
            )
    return out


def _always_available(a: Action) -> bool:
    """恒可用行为（C0 8.5）。"""
    return (
        isinstance(a.visible_when, CondTrue)
        and a.enabled_when is None
        and a.repeat == Repeat.repeatable
        and a.time_cost >= 1
        and not any(isinstance(e, EnterInterrupt) for _, b in a.outcomes for e in b.effects)
    )


def _ends_with_exit(a: Action) -> bool:
    return all(b.effects and isinstance(b.effects[-1], ExitInterrupt) for _, b in a.outcomes)


def _check_scene_rules(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []
    total_steps = sc.time.ticks * sc.time.steps_per_tick
    for scene in sc.scenes:
        for a in scene.actions:
            if not is_display(a) and not 1 <= a.time_cost <= total_steps:
                out.append(
                    _issue(
                        codes.E_TIME_COST,
                        f"{a.id} 的 time_cost 必须在 1 到 {total_steps} 之间",
                        [a.id],
                    )
                )
        always = [a for a in scene.actions if _always_available(a)]
        if scene.kind == SceneKind.normal:
            if not always:
                out.append(
                    _issue(
                        codes.E_NO_ALWAYS_ACTION, f"普通场景 {scene.id} 没有恒可用行为", [scene.id]
                    )
                )
            continue
        # 打断场景
        if not any(_ends_with_exit(a) for a in always):
            out.append(
                _issue(
                    codes.E_INTERRUPT_NO_EXIT,
                    f"打断场景 {scene.id} 缺少「恒可用且每个结果都以 exit_interrupt 结尾」的行为",
                    [scene.id],
                )
            )
        for a in scene.actions:
            for outcome, b in a.outcomes:
                if not b.effects or not isinstance(
                    b.effects[-1], ExitInterrupt | MoveTo | EndScenario
                ):
                    out.append(
                        _issue(
                            codes.E_INTERRUPT_EXIT,
                            f"打断场景行为 {a.id} 的结果 {outcome.value} 必须以 "
                            "exit_interrupt / move_to / end_scenario 结尾",
                            [a.id],
                        )
                    )
                    break
        for a in scene.actions:
            if any(isinstance(e, EnterInterrupt) for _, b in a.outcomes for e in b.effects):
                out.append(
                    _issue(
                        codes.E_NESTED_INTERRUPT, f"打断场景行为 {a.id} 含 enter_interrupt", [a.id]
                    )
                )
    return out


def _check_polarity(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []

    def strict(cond: Condition | None, owner: str, where: str) -> None:
        if cond is None:
            return
        for k, positive in knowledge_polarity(cond):
            if not positive:
                out.append(
                    _issue(
                        codes.E_POLARITY,
                        f"{owner} 的 {where} 中出现负极性知识条件 has({k})",
                        [owner, k],
                    )
                )

    for scene in sc.scenes:
        for a in scene.actions:
            if not is_display(a):
                strict(a.visible_when, a.id, "visible_when")
            strict(a.enabled_when, a.id, "enabled_when")
    for ev in sc.events:
        strict(ev.when, ev.id, "when")
    return out


def _check_structure(sc: Scenario) -> list[Issue]:
    out: list[Issue] = []
    st = sc.structure
    scene = next((s for s in sc.scenes if s.id == st.start_scene), None)
    if scene is not None and scene.kind != SceneKind.normal:
        out.append(_issue(codes.E_STRUCTURE, f"起始场景 {scene.id} 必须是 normal 场景", [scene.id]))
    act_order = {a.id: a.order for a in st.acts}
    if (
        scene is not None
        and scene.act in act_order
        and act_order[scene.act] != min(act_order.values())
    ):
        out.append(
            _issue(
                codes.E_STRUCTURE,
                f"起始场景 {scene.id} 必须属于 order 最小的幕",
                [scene.id, scene.act],
            )
        )
    if sorted(a.order for a in st.acts) != list(range(len(st.acts))):
        out.append(_issue(codes.E_STRUCTURE, "acts.order 必须恰好为 0..n-1 连续", []))
    types = {e.type for e in sc.endings}
    for t in (EndingType.true_end, EndingType.fail, EndingType.survive):
        if t not in types:
            out.append(_issue(codes.E_STRUCTURE, f"至少需要一个 {t.value} 结局", []))
    return out


def _check_dim_limit(sc: Scenario, scale: ScaleConfig) -> list[Issue]:
    out: list[Issue] = []
    q = sc.qualities

    def rng(name: str, n: int, bounds: tuple[int, int]) -> None:
        lo, hi = bounds
        if not lo <= n <= hi:
            out.append(_issue(codes.E_DIM_LIMIT, f"{name} = {n}，应在 [{lo}, {hi}] 内", [name]))

    def cap(name: str, n: int, hi: int) -> None:
        if n > hi:
            out.append(_issue(codes.E_DIM_LIMIT, f"{name} = {n}，超过上限 {hi}", [name]))

    actions = [a for s in sc.scenes for a in s.actions]
    rng("scenes", len(sc.scenes), scale.scenes)
    rng("actions", len(actions), scale.actions)
    rng("ticks", sc.time.ticks, scale.ticks)
    cap("total_steps", sc.time.ticks * sc.time.steps_per_tick, scale.max_total_steps)
    cap("tiered_vars", len(q.tiered), scale.max_tiered_vars)
    cap(
        "irreversible_flags",
        sum(1 for f in q.flags if not f.reversible),
        scale.max_irreversible_flags,
    )
    cap(
        "reversible_flags",
        sum(1 for f in q.flags if f.reversible),
        scale.max_reversible_flags,
    )
    effectful_once = sum(
        1
        for a in actions
        if a.repeat == Repeat.once
        and any(b.effects or b.cost_tags or b.disposition_tags for _, b in a.outcomes)
    )
    cap("effectful_once", effectful_once, scale.max_effectful_once)
    cap("knowledge", len(q.knowledge), scale.max_knowledge)
    return out


def _check_event_at_init(sc: Scenario) -> list[Issue]:
    try:
        idx = build_index(sc)
        s0 = initial_state(sc, idx)
        out: list[Issue] = []
        for ev in sc.events:
            if (
                ev.kind == EventKind.conditional
                and ev.when is not None
                and eval_condition(sc, idx, s0, ev.when)
            ):
                out.append(
                    _issue(
                        codes.E_EVENT_AT_INIT,
                        f"条件事件 {ev.id} 的 when 在初始状态下就成立",
                        [ev.id],
                    )
                )
        return out
    except Exception:  # 坏输入不得让静态检查抛异常；根因已由其余检查报告
        return []


# ---------------------------------------------------------------- 入口


def static_checks(sc: Scenario, scale: ScaleConfig) -> list[Issue]:
    """核心 V3：一次收集全部静态问题（不含插件码 E_CONCLUSION_CYCLE、E_CP_*）。"""
    d = _defined(sc)
    out: list[Issue] = []
    dup = _check_id_dup(sc)
    out += dup
    ref = _check_ref_missing(sc, d)
    out += ref
    out += _check_local_scope(sc)
    out += _check_local_event_scope(sc)
    out += _check_timeline_cycle(sc)
    out += _check_fact_conflict(sc)
    out += _check_tier_event_ref(sc)
    out += _check_clock(sc)
    out += _check_scene_rules(sc)
    out += _check_polarity(sc)
    out += _check_structure(sc)
    out += _check_dim_limit(sc, scale)
    if not dup and not ref:
        out += _check_event_at_init(sc)
    return out
