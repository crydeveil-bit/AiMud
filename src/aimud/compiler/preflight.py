"""只用声明域证明条件不可能成立。跨场景的实际可达性仍由 M2 判定。"""

import logging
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


type _Split = tuple[str, list[tuple[int, int]]]
type _Verdict = bool | _Split | None


def _classify(
    args: Sequence[Condition], domain: Bounds, scene: str | None, *, conjunction: bool, neg: bool
) -> _Verdict:
    """对整个区间判真、判假、选一处比较边界细分，或保留缺失声明造成的未知。"""
    result: _Verdict = conjunction
    for arg in args:
        value = _test(arg, domain, scene, neg)
        if value is (not conjunction):
            return value
        if isinstance(value, tuple) and not isinstance(result, tuple):
            result = value
        elif value is None and isinstance(result, bool):
            result = None
    return result


def _test(cond: Condition, domain: Bounds, scene: str | None, neg: bool) -> _Verdict:
    if isinstance(cond, CondNot):
        return _test(cond.arg, domain, scene, not neg)
    if isinstance(cond, CondAll | CondAny):
        return _classify(
            cond.args, domain, scene, conjunction=isinstance(cond, CondAll) != neg, neg=neg
        )
    if isinstance(cond, CondTrue):
        return not neg
    if isinstance(cond, CondAtScene):
        if scene is not None:
            return (cond.scene == scene) != neg
        if any(k.startswith("SC_") and k != cond.scene and v == (1, 1) for k, v in domain.items()):
            return neg
        key, op, value = cond.scene, "eq", 1
    elif isinstance(cond, CondFlag):
        key, op, value = cond.var, "eq", int(cond.value)
    elif isinstance(cond, CondHas):
        key, op, value = cond.k, "eq", 1
    else:
        key = "clock" if isinstance(cond, CondClockCmp) else cond.var
        op, value = cond.cmp.value, cond.value
        if key not in domain:
            return None
    lo, hi = domain.get(key, (0, 1))
    if neg:
        op = _NEGATE[op]
    yes = [(a, b) for a, b in _narrow(lo, hi, op, value) if a <= b]
    if not yes:
        return False
    if yes == [(lo, hi)]:
        return True
    no = [(a, b) for a, b in _narrow(lo, hi, _NEGATE[op], value) if a <= b]
    return key, no + yes


def possible(
    domain: Bounds, *conditions: Condition | None, scene: str | None = None
) -> bool | None:
    """只细分未决比较涉及的区间。分支预算按不同值域计，不按语法树长度计。"""
    args = [c for c in conditions if c is not None]
    stack = [domain]
    unknown = False
    for _ in range(1024):
        if not stack:
            break
        region = stack.pop()
        result = _classify(args, region, scene, conjunction=True, neg=False)
        if result is True:
            return True
        if result is None:
            unknown = True
        elif isinstance(result, tuple):
            key, intervals = result
            stack.extend(region | {key: span} for span in intervals)
    if not stack and not unknown:
        return False
    logging.getLogger(__name__).warning(
        "条件预检未决（%s），交由作用域检查与 M2 全图判定",
        "缺少声明域" if unknown else "值域分支达到上限",
    )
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


def _item_sources(draft: StructuralScenario, domain: Bounds) -> Bounds:
    """按完整结果块计算库存可能范围。外部菜单只能读到块末库存，先取后给不能自举。"""
    hooks = {h.grants_item for h in draft.structure.entry_hooks}
    items = draft.qualities.items
    limits = {i.id: i.max for i in items}
    spans = {
        i.id: (min(i.initial, 1), max(i.initial, 1)) if i.id in hooks else (i.initial, i.initial)
        for i in items
    }
    if not spans:
        return {}
    # 用宽松的守卫值域迭代可用来源；只要某一分支未决，就保留它的生产能力。
    blocks: list[tuple[str | None, tuple[Condition | None, ...], Sequence[Effect]]] = [
        (s.id, (a.visible_when, a.enabled_when), b.effects)
        for s in draft.scenes
        for a in s.actions
        for _, b in a.outcomes
    ]
    blocks.extend((None, (e.when,), e.effects) for e in draft.events)
    flows = []
    for scene, guards, effects in blocks:
        if any(isinstance(e, EndScenario) for e in effects):
            continue
        net: dict[str, int] = {}
        need: dict[str, int] = {}
        for effect in effects:
            if isinstance(effect, GiveItem | TakeItem) and effect.var in spans:
                key = effect.var
                delta = effect.count if isinstance(effect, GiveItem) else -effect.count
                net[key] = net.get(key, 0) + delta
                need[key] = max(need.get(key, 0), -net[key])
        if net:
            flows.append((scene, guards, net, need))
    # 每个上下界至多扩展一次。不能把一次性来源当作精确计数，仍由 M2 复核。
    while True:
        previous = spans.copy()
        for scene, guards, net, need in flows:
            if any(n > spans[key][1] for key, n in need.items()):
                continue
            if possible(domain | spans, *guards, scene=scene) is False:
                continue
            for key, delta in net.items():
                lo, hi = spans[key]
                spans[key] = (0 if delta < 0 else lo, limits[key] if delta > 0 else hi)
        if previous == spans:
            return spans


def _check_demand(owner: str, effects: Sequence[Effect], inventory: Bounds) -> None:
    """终止块也须按顺序有足够库存。只拒绝连最大可能库存都无法支付的消费。"""
    available: dict[str, int] = {}
    for effect in effects:
        if isinstance(effect, GiveItem | TakeItem) and effect.var in inventory:
            key = effect.var
            delta = effect.count if isinstance(effect, GiveItem) else -effect.count
            available[key] = available.get(key, inventory[key][1]) + delta
            if available[key] < 0:
                raise GateError(
                    issues.E_RANGE_DEF, "物品消费超过初值、入口与可用生产来源的上界", owner, key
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
    written = {i.id for i in q.items}  # 物品单独按生产、消费方向计算区间。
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
            if isinstance(effect, SetFlag | SetProgress | AddProgress):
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
    domain = bounds(max(a.time.ticks for a in draft.structure.acts) - 1, q) | fixed
    inventory = _item_sources(draft, domain)
    domain.update(inventory)
    for ev in draft.events:
        if (
            ev.when
            and (keys := referenced_ids(ev.when).intersection(fixed.keys() | inventory.keys()))
            and possible(domain, ev.when) is False
        ):
            raise GateError(
                issues.E_DEAD_EVENT, "条件依赖无非终止写入来源的变量", ev.id, *sorted(keys)
            )
        _check_demand(ev.id, ev.effects, inventory)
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
            for _, block in action.outcomes:
                _check_demand(action.id, block.effects, inventory)
