"""只用声明域证明条件不可能成立。跨场景的实际可达性仍由 M2 判定。"""

from collections.abc import Iterable, Sequence

from aimud.archetypes.investigation import InvestigationPlugin
from aimud.compiler.common import GateError
from aimud.contracts import issues
from aimud.contracts.conditions import (
    CondAll,
    CondAny,
    CondAtScene,
    CondClockCmp,
    CondFlag,
    CondHas,
    Condition,
    CondNot,
    CondTrue,
    referenced_ids,
)
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE
from aimud.contracts.effects import (
    AddProgress,
    AdvanceAct,
    Effect,
    EndScenario,
    GiveItem,
    GrantKnowledge,
    SetFlag,
    SetProgress,
    TakeItem,
)
from aimud.contracts.enums import Direction, ScaleTier
from aimud.contracts.pipeline import (
    DraftEvent,
    DraftOutcomeBlock,
    DraftQualities,
    DraftVariant,
    MacroPlan,
    StructuralScenario,
    materialize_structural_preview,
)
from aimud.contracts.scenario import Scenario

type Bounds = dict[str, tuple[int, int]]
_NEGATE = {"lt": "ge", "le": "gt", "gt": "le", "ge": "lt", "eq": "ne", "ne": "eq"}


def bounds(clock_max: int, *groups: DraftQualities) -> Bounds:
    result = {"clock": (0, clock_max)}
    for q in groups:
        result.update({p.id: (p.min, p.max) for p in q.progress})
        result.update({i.id: (0, i.max) for i in q.items})
        for tier in q.tiered:
            # 入口侵蚀绑定覆盖 initial，基线从 0 开始。态度可双向变化。
            low = tier.initial if tier.kind == "cost" and not tier.entry_binding else 0
            result[tier.id] = (low, len(tier.tiers) - 1)
    return result


def _narrow(lo: int, hi: int, op: str, value: int) -> list[tuple[int, int]]:
    if op == "ne":
        return [(lo, min(hi, value - 1)), (max(lo, value + 1), hi)]
    if op in ("eq", "ge", "gt"):
        lo = max(lo, value + (op == "gt"))
    if op in ("eq", "le", "lt"):
        hi = min(hi, value - (op == "lt"))
    return [(lo, hi)]


def possible(
    domain: Bounds, *conditions: Condition | None, scene: str | None = None
) -> bool | None:
    """求条件合取的可满足性。仅在所有分支都矛盾时返回 False，分支过多则交给 M2。"""
    pending = [(c, False) for c in conditions if c is not None]
    stack = [(domain, pending)]
    for _ in range(1024):
        if not stack:
            return False
        limits, todo = stack.pop()
        if not todo:
            return True
        cond, neg = todo.pop()
        if isinstance(cond, CondNot):
            stack.append((limits, [*todo, (cond.arg, not neg)]))
        elif isinstance(cond, CondAll | CondAny):
            # 德摩根律。每个分支独立缩窄区间，不用遍历整段整数值域。
            if isinstance(cond, CondAll) != neg:
                stack.append((limits, [*todo, *((c, neg) for c in cond.args)]))
            else:
                if len(stack) + len(cond.args) > 1024:
                    return None
                stack.extend((limits, [*todo, (c, neg)]) for c in cond.args)
        elif isinstance(cond, CondTrue):
            if not neg:
                stack.append((limits, todo))
        else:
            if isinstance(cond, CondAtScene):
                if scene is not None:
                    if (cond.scene == scene) != neg:
                        stack.append((limits, todo))
                    continue
                if not neg and any(
                    other.startswith("SC_") and other != cond.scene and interval == (1, 1)
                    for other, interval in limits.items()
                ):
                    continue
                key, op, value = cond.scene, "eq", 1
            elif isinstance(cond, CondFlag):
                key, op, value = cond.var, "eq", int(cond.value)
            elif isinstance(cond, CondHas):
                key, op, value = cond.k, "eq", 1
            else:
                key = "clock" if isinstance(cond, CondClockCmp) else cond.var
                op, value = cond.cmp.value, cond.value
                if key not in limits:
                    return None  # 未声明引用由作用域检查定位
            lo, hi = limits.get(key, (0, 1))
            for a, b in _narrow(lo, hi, _NEGATE[op] if neg else op, value):
                if a <= b:
                    stack.append((limits | {key: (a, b)}, todo.copy()))
    return None


def require_possible(
    domain: Bounds,
    code: str,
    owner: str,
    field: str,
    *conditions: Condition | None,
    scene: str | None = None,
) -> None:
    if possible(domain, *conditions, scene=scene) is not False:
        return
    keys = {"clock"}
    for cond in conditions:
        if cond:
            keys.update(referenced_ids(cond))
    ranges = "，".join(f"{k}={lo}..{hi}" for k, (lo, hi) in domain.items() if k in keys)
    raise GateError(
        code, f"{field} 条件永假，请检查比较边界及互斥条件。已完成格数与变量范围 {ranges}", owner
    )


def check_variants(
    domain: Bounds,
    owner: str,
    field: str,
    variants: Sequence[DraftVariant],
    *guards: Condition | None,
    scene: str | None = None,
    previous: Iterable[Condition] = (),
) -> None:
    # 默认项是否被遮蔽仍由 G5.5 按实际命中情况及来源路由。
    skipped = [CondNot(op="not", arg=c) for c in previous]
    for i, variant in enumerate(variants):
        if variant.when is not None:
            require_possible(
                domain,
                issues.E_TEXT_DEAD_VARIANT,
                owner,
                f"{field}[{i}]",
                *guards,
                variant.when,
                *skipped,
                scene=scene,
            )
            skipped.append(CondNot(op="not", arg=variant.when))


def requires_final(
    plan: MacroPlan,
    domain: Bounds,
    *conditions: Condition | None,
    scene: str | None = None,
) -> bool | None:
    """把全部 final 消费标记固定为假，不能再满足时才构成有效前置。"""
    flags = {cp.consume_flag: (0, 0) for cp in plan.choice_points if cp.stage == "final"}
    reachable = possible(domain | flags, *conditions, scene=scene)
    return None if reachable is None else not reachable


def _initial_values(q: DraftQualities) -> dict[str, int]:
    initial = {p.id: p.initial for p in q.progress}
    initial.update({i.id: i.initial for i in q.items})
    initial.update({f.id: int(f.initial) for f in q.flags})
    initial.update({t.id: t.initial for t in q.tiered if not t.entry_binding})
    initial.update({k.id: 0 for k in q.knowledge})
    return initial


def check_start_event(
    plan: MacroPlan, local: DraftQualities, scene: str, event: DraftEvent
) -> None:
    """起点局部事件不能在任何入口初态为真。G2 已校验钩子见证及物品独占性。"""
    q = plan.global_qualities
    fixed = _initial_values(q) | _initial_values(local) | {"clock": 0}
    domain = {key: (v, v) for key, v in fixed.items()}
    domain.update({hook.grants_item: (0, 1) for hook in plan.entry_hooks})
    bound = [t.id for t in q.tiered if t.entry_binding]
    # 所有侵蚀绑定共享同一入口档。
    for band in range(3 if bound else 1):
        domain.update({key: (band, band) for key in bound})
        if possible(domain, event.when, scene=scene) is True:
            raise GateError(
                issues.E_EVENT_AT_INIT,
                "起点事件在开局即满足，请增加行动后才成立的条件",
                scene,
                event.id,
            )


def check_consume_writes(
    owners: dict[str, str], source: str, effects: Sequence[Effect], candidate_of: str | None = None
) -> None:
    """生成合同比一般的变相门控更严格。即使不授予知识也不能代写消费标记。"""
    for effect in effects:
        if (
            isinstance(effect, SetFlag)
            and (cp := owners.get(effect.var))
            and (candidate_of != cp or not effect.value)
        ):
            raise GateError(
                issues.E_CP_GATED,
                "消费标记仅本题候选可置 true，其他行为和事件不得写入，禁止置 false",
                cp,
                source,
                effect.var,
            )


def check_sources(draft: StructuralScenario, *, preview: Scenario | None = None) -> None:
    """G4 全部完成后才能断言缺少写入点。只看未终止路径能留下的值。"""
    if preview is None:
        preview = materialize_structural_preview(draft)
    # 复用 V3 的证据闭包与按动作合并结果的写入规则（与规模阈值无关）。
    plugin = InvestigationPlugin(
        SMALL_SCALE if draft.meta.scale == ScaleTier.small else MEDIUM_SCALE
    )
    if gated := plugin._check_gated(preview, preview.structure.archetype_data):
        raise GateError.from_issues(gated)
    q = draft.qualities
    written = {h.grants_item for h in draft.structure.entry_hooks}
    destinations: set[str] = set()
    directions: set[tuple[str, Direction]] = set()
    blocks: list[DraftOutcomeBlock | DraftEvent] = [
        b for s in draft.scenes for a in s.actions for _, b in a.outcomes
    ]
    blocks.extend(draft.events)
    for block in blocks:
        ends = {e.ending for e in block.effects if isinstance(e, EndScenario)}
        if ends:
            destinations.update(ends)
            continue  # 终止后不再扫描条件事件，且不可能再打开菜单。
        for effect in block.effects:
            if isinstance(effect, SetFlag | SetProgress | AddProgress | GiveItem | TakeItem):
                written.add(effect.var)
            elif isinstance(effect, GrantKnowledge):
                written.add(effect.k)
        if any(isinstance(e, AdvanceAct) for e in block.effects):
            continue  # 换幕可携带变量，但终止效果会跳过标签。
        directions.update((t.var, Direction.up) for t in block.cost_tags)
        directions.update((t.var, t.direction) for t in block.disposition_tags)
    written.update(var for var, _ in directions)
    for tier in q.tiered:
        for crossing in tier.cross_events:
            if (tier.id, crossing.direction) not in directions:
                raise GateError(
                    issues.E_DEAD_EVENT, "缺少能触发该方向跨档的标签", crossing.event, tier.id
                )

            if tier.kind == "disposition":
                # 到达起始档或越过它之前，必须先向相反方向离开。
                up = crossing.direction == Direction.up
                reverse = Direction.down if up else Direction.up
                needs_reverse = (
                    crossing.tier <= tier.initial if up else crossing.tier >= tier.initial
                )
                if needs_reverse and (tier.id, reverse) not in directions:
                    raise GateError(
                        issues.E_DEAD_EVENT,
                        f"该跨档须先由 {reverse.value} 标签移到目标档另一侧",
                        crossing.event,
                        tier.id,
                    )

    for ending in draft.endings:
        if ending.id not in destinations:
            raise GateError(issues.E_DEAD_ENDING, "所有动作和事件都未交付该结局", ending.id)
    initial = _initial_values(q)
    fixed = {key: (v, v) for key, v in initial.items() if key not in written}
    if not fixed:
        return
    domain = bounds(max(a.time.ticks for a in draft.structure.acts) - 1, q) | fixed
    for ev in draft.events:
        if (
            ev.when
            and (keys := referenced_ids(ev.when).intersection(fixed))
            and possible(domain, ev.when) is False
        ):
            raise GateError(
                issues.E_DEAD_EVENT, "条件依赖无非终止写入来源的变量", ev.id, *sorted(keys)
            )
    for scene in draft.scenes:
        for action in scene.actions:
            guards = action.visible_when, action.enabled_when
            if possible(domain, *guards, scene=scene.id) is False:
                code = (
                    issues.E_DEAD_ACTION
                    if possible(domain, action.visible_when, scene=scene.id) is False
                    else issues.E_GREY_FOREVER
                )
                raise GateError(code, "菜单前置条件缺少有效写入来源", action.id)
