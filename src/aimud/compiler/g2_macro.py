"""G2 生成分幕宏观结构，提前排除不能落地的全局规划。"""

import warnings
from collections import Counter
from collections.abc import Iterable

from pydantic import ValidationError
from pydantic_core import PydanticCustomError

from aimud.archetypes.planning import required_redundancy, validate_macro_investigation
from aimud.compiler.common import GateError, envelope, invoke
from aimud.compiler.g3_skeleton import build_topology_skeleton
from aimud.compiler.preflight import (
    bounds,
    check_consume_writes,
    check_variants,
    require_possible,
    requires_final,
)
from aimud.contracts import issues
from aimud.contracts.conditions import CondAll, CondHas, knowledge_polarity, referenced_ids
from aimud.contracts.config import ScaleConfig
from aimud.contracts.effects import (
    AdvanceAct,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GiveItem,
    GrantKnowledge,
    MoveTo,
)
from aimud.contracts.entry import witness
from aimud.contracts.enums import (
    Direction,
    EndingType,
    EventKind,
    RewardClass,
    TriggerMode,
    is_safe_outcome,
)
from aimud.contracts.ids import is_local_id
from aimud.contracts.llm import LLMClient
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import (
    DraftCodexPlan,
    EndingPlan,
    G3Artifact,
    GenSpec,
    GlobalEventDraft,
    LayerEnvelope,
    MacroPlan,
    SeedCard,
    _validate_order,
)
from aimud.contracts.truth import Truth
from aimud.validator.static import _effect_refs


def _unique(values: Iterable[str]) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise GateError(issues.E_ID_DUP, "宏观规划中的标识重复", value)
        seen.add(value)


def _limits(name: str, count: int, limit: int | tuple[int, int], *refs: str) -> None:
    lo, hi = (0, limit) if isinstance(limit, int) else limit
    if not lo <= count <= hi:
        raise GateError(issues.E_DIM_LIMIT, f"{name}={count}，允许 {lo}..{hi}", *refs)


def _dimensions(plan: MacroPlan, scale: ScaleConfig) -> dict[str, set[str]]:
    q = plan.global_qualities
    acts = sorted(plan.acts, key=lambda a: a.order)
    _limits("幕数", len(acts), scale.acts)
    if [a.order for a in acts] != list(range(len(acts))):
        raise GateError(issues.E_STRUCTURE, "幕序须从 0 连续递增")
    if len(acts[0].entry_slots) != 1 or acts[0].entry_offset is not None:
        raise GateError(issues.E_STRUCTURE, "首幕只能有一个入口且无偏移", acts[0].id)
    _unique(a.id for a in acts)
    _unique(s.slot_id for a in acts for s in a.entry_slots)
    for group in (q.tiered, plan.global_events, plan.endings, plan.entry_hooks, plan.codex_plans):
        _unique(x.id for x in group)
    _unique(e.meta.reward_key for e in plan.endings)
    _limits("档位变量", len(q.tiered), scale.max_tiered_vars)
    _limits(
        "侵蚀绑定", sum(t.entry_binding is not None for t in q.tiered), scale.max_entry_bindings
    )
    _limits("知识总量", len(q.knowledge), scale.max_knowledge)
    _limits("钩子", len(plan.entry_hooks), scale.max_hooks)
    variables = [*q.knowledge, *q.progress, *q.flags, *q.items]
    _unique(v.id for v in variables)
    owners = {a.id for a in acts}
    for v in variables:
        if v.act not in owners or is_local_id(v.id):
            raise GateError(issues.E_ACT_SCOPE, "全局变量缺少有效的所属幕", v.id)
    for spine in plan.progress_spines:
        if not any(p.id == spine for p in q.progress):
            raise GateError(issues.E_REF_MISSING, "主线进度未声明", spine)

    visible: dict[str, set[str]] = {}
    incoming: set[str] = set()
    for act in acts:
        aid = act.id
        _limits("格数", act.time.ticks, scale.ticks_per_act, aid)
        _limits("步数", act.time.ticks * act.time.steps_per_tick, scale.max_steps_per_act, aid)
        if act.entry_offset and act.entry_offset.offsets[-1] >= act.time.steps_per_tick:
            raise GateError(issues.E_OFFSET_DEF, "偏移必须小于每格步数", aid)
        _unique(act.interface_vars)
        _limits("接口数量", len(act.interface_vars), scale.max_interface_vars, aid)
        visible[aid] = incoming | {v.id for v in variables if v.act == aid}
        incoming = set(act.interface_vars)
        if not incoming <= visible[aid] or (act.order == len(acts) - 1 and incoming):
            raise GateError(issues.E_ACT_SCOPE, "接口只能传递本幕可见变量且终幕必须为空", aid)
        _limits(
            "幕内知识",
            sum(k.id in visible[aid] for k in q.knowledge),
            scale.max_knowledge_per_act,
            aid,
        )
        rev = sum(f.reversible for f in q.flags if f.act == aid)
        _limits("可逆标记", rev, scale.max_reversible_flags, aid)
        _limits(
            "不可逆标记",
            sum(f.act == aid for f in q.flags) - rev,
            scale.max_irreversible_flags,
            aid,
        )
    return visible


def _check_crossings(plan: MacroPlan) -> None:
    for tier in plan.global_qualities.tiered:
        if tier.kind != "cost":
            continue
        start = 0 if tier.entry_binding else tier.initial
        for crossing in tier.cross_events:
            if crossing.direction == Direction.down or crossing.tier <= start:
                raise GateError(
                    issues.E_DEAD_EVENT,
                    f"代价档只能上升，cross_events 仅可用 up 且目标 tier 必须大于起始下界 {start}",
                    tier.id,
                    crossing.event,
                )


def _clock(plan: MacroPlan) -> None:
    events = {e.id: e for e in plan.global_events}
    order = {a.id: a.order for a in plan.acts}
    fails = {e.id for e in plan.endings if e.type == EndingType.fail}
    placed: Counter[str] = Counter()
    true_ids = {e.id for e in plan.endings if e.type == EndingType.true_end}
    protected = {cp.consume_flag: cp.id for cp in plan.choice_points}
    for e in plan.global_events:
        check_consume_writes(protected, e.id, e.effects)
        if is_local_id(e.id) or (e.act is not None and e.act not in order):
            raise GateError(issues.E_ACT_SCOPE, "全局事件归属非法", e.id)
        for effect in e.effects:
            if (
                isinstance(effect, EndScenario)
                and effect.ending in true_ids
                and e.kind != EventKind.conditional
            ):
                raise GateError(
                    issues.E_CP_FINAL_BYPASS,
                    "tick 或 tier_cross 不得直达真结局，请由终局正确候选交付",
                    e.id,
                    effect.ending,
                )
            if isinstance(effect, AdvanceAct) and (
                e.act is None or order.get(effect.act) != order[e.act] + 1
            ):
                raise GateError(issues.E_ACT_ADVANCE, "只能换到下一幕", e.id, effect.act)
    for act in plan.acts:
        if [c.tick for c in act.ticks] != list(range(1, act.time.ticks + 1)):
            raise GateError(issues.E_CLOCK_KEYS, "幕钟格号缺漏或乱序", act.id)
        for cell in act.ticks:
            for eid in cell.events:
                ev = events.get(eid)
                if ev is None or ev.kind != EventKind.tick or ev.act != act.id:
                    raise GateError(issues.E_CLOCK_KEYS, "幕钟须引用本幕格事件", act.id, eid)
                placed[eid] += 1
        final = act.ticks[-1].events
        exits = [
            (eid, eff)
            for eid in final
            for eff in events[eid].effects
            if isinstance(eff, EndScenario | AdvanceAct)
        ]
        if len(exits) != 1 or exits[0][0] != final[-1]:
            raise GateError(issues.E_CLOCK_END_UNBOUND, "末格须以唯一去向事件结束", act.id)
        last = exits[0][1]
        if isinstance(last, EndScenario):
            if last.ending not in fails:
                raise GateError(issues.E_CLOCK_END_UNBOUND, "超时结局必须是失败", act.id)
            for cell in act.ticks[-2:]:
                if not any(events[eid].is_doom_omen for eid in cell.events):
                    raise GateError(issues.E_TIMEOUT_OMEN_MISSING, "超时前两格均需征兆", act.id)
    for e in plan.global_events:
        if e.kind == EventKind.tick and placed[e.id] != 1:
            raise GateError(issues.E_CLOCK_KEYS, "格事件须恰好出现一次", e.id)


def _summaries(plan: MacroPlan, visible: dict[str, set[str]]) -> None:
    knowledge = {k.id: k for k in plan.global_qualities.knowledge}
    seen: set[frozenset[str]] = set()
    for k in knowledge.values():
        if not k.summary_of:
            continue
        keys = frozenset(k.summary_of)
        if (
            len(keys) < 2
            or len(keys) != len(k.summary_of)
            or keys in seen
            or k.act is None
            or not keys <= visible[k.act]
            or any(x not in knowledge or knowledge[x].summary_of for x in k.summary_of)
            or not set(k.fact_refs) <= {f for x in k.summary_of for f in knowledge[x].fact_refs}
        ):
            raise GateError(issues.E_SUMMARY_DEF, "摘要材料、可见域或事实范围非法", k.id)
        seen.add(keys)
        grants = [
            event
            for event in plan.global_events
            for eff in event.effects
            if isinstance(eff, GrantKnowledge) and eff.k == k.id
        ]
        if len(grants) != 1:
            raise GateError(issues.E_SUMMARY_DEF, "摘要必须由唯一事件授予", k.id)
        event = grants[0]
        if (
            event.kind != EventKind.conditional
            or event.act != k.act
            or event.trigger_mode != TriggerMode.once
            or not isinstance(event.when, CondAll)
            or event.when.args != [CondHas(op="has", k=x) for x in k.summary_of]
            or len(event.effects) != 1
            or event.cost_tags
            or event.disposition_tags
        ):
            raise GateError(
                issues.E_SUMMARY_DEF, "摘要事件须按材料顺序触发并仅授予摘要", k.id, event.id
            )


def _check_global_refs(plan: MacroPlan, graph: G3Artifact, visible: dict[str, set[str]]) -> None:
    """全局事件和结局不能等到 G4 再补定义。场景占位已经过 G3 绑定。"""
    tiers = {t.id for t in plan.global_qualities.tiered}
    variables = tiers.union(*visible.values())
    endings = {e.id for e in plan.endings}
    scene_act = {c.scene: c.act for c in graph.contracts}
    crosses = Counter(c.event for t in plan.global_qualities.tiered for c in t.cross_events)
    if crosses != Counter(e.id for e in plan.global_events if e.kind == EventKind.tier_cross):
        raise GateError(issues.E_TIER_EVENT_REF, "cross_events 与 tier_cross 事件须按 ID 一一对应")

    def check(owner: str, keys: set[str], acts: set[str]) -> None:
        for key in sorted(keys):
            if key.startswith("SC_"):
                continue  # 已由场景绑定器检查
            if key not in variables:
                raise GateError(
                    issues.E_REF_MISSING, "请先在 global_qualities 声明变量", owner, key
                )
            for act in sorted(acts):
                if key not in tiers and key not in visible[act]:
                    raise GateError(
                        issues.E_ACT_SCOPE, "变量在使用幕不可见，请核对接口", owner, key, act
                    )

    ending_acts: dict[str, set[str]] = {eid: set() for eid in endings}
    owners = {e.id: e.act for e in plan.global_events}
    ticks = {a.id: a.time.ticks for a in plan.acts}
    last = max(ticks.values())
    true_ids = {e.id for e in plan.endings if e.type == EndingType.true_end}
    cells = {eid: cell.tick for a in plan.acts for cell in a.ticks for eid in cell.events}
    for event in graph.bound_macro.bound_global_events:
        owner = owners[event.id]
        acts = {owner} if owner else set(visible)
        keys = set(referenced_ids(event.when)) if event.when else set()
        if event.when and any(not positive for _, positive in knowledge_polarity(event.when)):
            raise GateError(issues.E_POLARITY, "事件 when 中的 has 必须为正极性", event.id)
        for variant in event.text:
            if variant.when:
                keys.update(referenced_ids(variant.when))
        tags = [t.var for t in event.cost_tags] + [t.var for t in event.disposition_tags]
        if len(tags) > 4:
            raise GateError(issues.E_QUERY_LIMIT, "单事件两类标签合计不得超过四项", event.id)
        keys.update(tags)
        for ref in _effect_refs(event.effects, event.id, None):
            if ref.id.startswith("ED_"):
                if ref.id not in endings:
                    raise GateError(issues.E_REF_MISSING, "事件指向未声明的结局", event.id, ref.id)
                ending_acts[ref.id].update(acts)
            elif not ref.id.startswith(("SC_", "AT_")):
                keys.add(ref.id)
        check(event.id, keys, acts)
        # 先跨档，再格事件，最后才是普通条件事件。末格终止会截断后者。
        limit = ticks[owner] if owner else last
        domain = bounds(limit - int(event.kind == EventKind.conditional), plan.global_qualities)
        if event.kind == EventKind.tick:
            # G3/G4 把单次耗时限制在一格内，故 tick 文本只能在绑定格取样。
            domain["clock"] = (cells[event.id], cells[event.id])
        require_possible(domain, issues.E_DEAD_EVENT, event.id, "when", event.when)
        check_variants(domain, event.id, "text_variants", event.text, event.when)
        guarded = requires_final(plan, domain, event.when) if event.when else False
        if guarded:
            warnings.warn(
                f"{event.id} 依赖终局消费标记，直接 end_scenario 后不再扫描事件，请勿重复交付",
                RuntimeWarning,
                stacklevel=3,
            )
        elif guarded is False and any(
            isinstance(e, EndScenario) and e.ending in true_ids for e in event.effects
        ):
            raise GateError(
                issues.E_CP_FINAL_BYPASS,
                "真结局须由终局正确候选交付，事件缺少终局消费前置",
                event.id,
            )
        for effect in event.effects:
            if (
                event.kind == EventKind.tier_cross
                and len(visible) > 1
                and isinstance(effect, MoveTo | EnterInterrupt | ExitInterrupt)
            ):
                raise GateError(issues.E_ACT_SCOPE, "多幕跨档事件不得使用空间效果", event.id)
            if (
                isinstance(effect, MoveTo | EnterInterrupt)
                and owner
                and scene_act[effect.scene] != owner
            ):
                raise GateError(
                    issues.E_ACT_SCOPE, "跨幕移动必须用 advance_act", event.id, effect.scene
                )
    events = {event.id: event for event in plan.global_events}
    for act in plan.acts:
        for cell in act.ticks[:-1]:
            for eid in cell.events:
                if any(isinstance(e, EndScenario | AdvanceAct) for e in events[eid].effects):
                    raise GateError(
                        issues.E_DEAD_EVENT,
                        "非末格 tick 直接结束或换幕会令后续格事件不可达",
                        act.id,
                        eid,
                    )
    for ending in plan.endings:
        # 结局可被不同幕引用，且在本步结算耗时之后取样。
        check_variants(
            bounds(last, plan.global_qualities), ending.id, "text_variants", ending.text_variants
        )
        for variant in ending.text_variants:
            if variant.when:
                check(ending.id, set(referenced_ids(variant.when)), ending_acts[ending.id])


def _check_summary_ticks(plan: MacroPlan) -> None:
    """同格 tick 连续执行，结局会截断随后的摘要条件事件。"""
    materials = {
        (summary.act, key): summary.id
        for summary in plan.global_qualities.knowledge
        for key in summary.summary_of
    }
    if not materials:
        return
    events = {event.id: event for event in plan.global_events}
    for act in plan.acts:
        earlier: set[str] = set()
        for cell in act.ticks:
            effects = [effect for eid in cell.events for effect in events[eid].effects]
            grants = {effect.k for effect in effects if isinstance(effect, GrantKnowledge)}
            if any(isinstance(effect, EndScenario) for effect in effects):
                for key in sorted(grants - earlier):
                    if (act.id, key) in materials:
                        raise GateError(
                            issues.E_SUMMARY_UNDELIVERED,
                            f"第 {cell.tick} 格首次授予摘要材料并触发结局，请把材料提前到更早的格",
                            act.id,
                            materials[act.id, key],
                            key,
                        )
            earlier.update(grants)


def _catalog(plan: MacroPlan, catalog: Catalog) -> None:
    items = {i.id: i for i in plan.global_qualities.items}
    first = next(a.id for a in plan.acts if a.order == 0)
    ids = {i.id for i in catalog.items}
    for item in items.values():
        if item.exportable is not None and item.exportable not in ids:
            raise GateError(issues.E_REF_MISSING, "目录中不存在带出物", item.id, item.exportable)
    grants = {e.var for ev in plan.global_events for e in ev.effects if isinstance(e, GiveItem)}
    for h in plan.entry_hooks:
        if witness(h, catalog) is None:
            raise GateError(issues.E_HOOK_NO_WITNESS, "入口钩子缺少可购买见证", h.id)
        obj = items.get(h.grants_item)
        if (
            obj is None
            or obj.id in grants
            or obj.act != first
            or obj.max != 1
            or obj.initial
            or obj.exportable is not None
        ):
            raise GateError(issues.E_HOOK_DEF, "钩子物品不满足入口约束", h.id, h.grants_item)
        grants.add(obj.id)


def _endings(plan: MacroPlan, spec: GenSpec, visible: dict[str, set[str]]) -> None:
    kinds = {e.type for e in plan.endings}
    if not {EndingType.true_end, EndingType.survive, EndingType.fail} <= kinds:
        raise GateError(issues.E_STRUCTURE, "缺少真结局、生还或失败结局")
    safe: set[str] = set()
    for ending in plan.endings:
        reward = ending.meta.reward_class
        escaped = is_safe_outcome(ending.meta.outcome)
        if escaped:
            safe.add(ending.id)
        match ending.type:
            case EndingType.true_end:
                valid = escaped and reward in (RewardClass.standard, RewardClass.major)
            case EndingType.survive:
                valid = escaped and reward in (RewardClass.none, RewardClass.minor)
            case EndingType.fail:
                valid = not escaped and reward == RewardClass.none
            case EndingType.hidden:
                valid = escaped or reward == RewardClass.none
        if not valid:
            raise GateError(issues.E_ENDING_META, "结局的命运与奖励不符合类型", ending.id)
    true_ids = {e.id for e in plan.endings if e.type == EndingType.true_end}
    for entry in plan.codex_plans:
        if not set(entry.unlock_on) <= true_ids or not set(entry.world_anchors) <= set(
            spec.world_anchors
        ):
            raise GateError(issues.E_CODEX_DEF, "档案只有真结局可以解锁且锚点须已声明", entry.id)
    if not set(plan.survival.safe_endings) <= safe:
        raise GateError(issues.E_NO_SAFE_ENDING, "保底线必须通往已声明的安全结局")
    for step in plan.survival.steps:
        if step.uses_check:
            raise GateError(issues.E_CHECK_DEF, "保底路线不得依赖检定", step.act)
        if step.act not in visible or not set(step.required_knowledge) <= visible[step.act]:
            raise GateError(issues.E_ACT_SCOPE, "保底路线使用了不可见的幕或知识", step.act)


def _budget_hints(plan: MacroPlan, visible: dict[str, set[str]], scale: ScaleConfig) -> None:
    # 独立供给途径数仅为全部采用 once 时的假设值。
    duties = required_redundancy(plan, scale)
    for act in plan.acts:
        if act.action_budget[0] > 7 * act.scene_budget[1]:
            warnings.warn(
                f"{act.id} 最少 {act.action_budget[0]} 个行为，最多 {act.scene_budget[1]} 个场景，"
                "平均每场超过 7 项。注意用有实际作用的条件错开选项，控制 option_density",
                RuntimeWarning,
                stacklevel=3,
            )
        bits = sum(k.id in visible[act.id] for k in plan.global_qualities.knowledge)
        paths = sum(duties.get(k.id, 0) for k in plan.global_qualities.knowledge if k.act == act.id)
        if bits > 10 or paths > 6:
            warnings.warn(
                f"{act.id} 可见知识 {bits} 位，若独立供给全用一次性行为则需 once {paths} 条，"
                "实际数量由 G4 决定，幂等调查优先用 repeatable",
                RuntimeWarning,
                stacklevel=3,
            )


def generate_macro(
    spec: GenSpec,
    seed_card: LayerEnvelope[SeedCard],
    truth: LayerEnvelope[Truth],
    catalog: Catalog,
    scale: ScaleConfig,
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
) -> LayerEnvelope[MacroPlan]:
    if spec.catalog_version != catalog.version:
        raise GateError(issues.E_CATALOG_DEF, "目录与生成规格锁定的版本不同")
    if scale.tier != spec.scale:
        raise GateError(issues.E_DIM_LIMIT, "规模与生成规格不一致")
    response = invoke(
        MacroPlan,
        "G2",
        "strong",
        "macro",
        {
            "spec": spec,
            "seed_card": seed_card.content,
            "truth": truth.content,
            "catalog": catalog,
            "scale": scale,
        },
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
    )
    plan = response.parsed
    if len(set(plan.progress_spines)) != len(plan.progress_spines):
        raise GateError(issues.E_ID_DUP, "progress_spines 不得重复")
    for entry in plan.codex_plans:
        if len(set(entry.fact_refs)) != len(entry.fact_refs):
            raise GateError(issues.E_ID_DUP, "codex_plans.fact_refs 不得重复", entry.id)
        try:
            DraftCodexPlan.model_validate(entry.model_dump())
        except ValidationError as exc:
            raise GateError(issues.E_SCHEMA, "档案引用须非空且各列表不得重复", entry.id) from exc
    owners: list[EndingPlan | GlobalEventDraft] = [*plan.endings, *plan.global_events]
    for owner in owners:
        try:
            _validate_order(owner.text_variants)
        except PydanticCustomError as exc:
            raise GateError(issues.E_VARIANT_DEFAULT, exc.message(), owner.id) from exc
    if problems := validate_macro_investigation(plan, scale):
        raise GateError.from_issues(problems)
    visible = _dimensions(plan, scale)
    facts = {f.id for f in truth.content.facts}
    for nodes in (plan.global_qualities.knowledge, plan.conclusions, plan.codex_plans):
        for node in nodes:
            if not set(node.fact_refs) <= facts:
                raise GateError(issues.E_REF_MISSING, "引用了 G1 未声明的事实", node.id)
    _summaries(plan, visible)
    _catalog(plan, catalog)
    _endings(plan, spec, visible)
    _clock(plan)
    _check_crossings(plan)
    _check_summary_ticks(plan)
    # 用相同种子预演 G3 的纯代码部分，预算、入口和事件绑定错误须由 G2 修正。
    graph = build_topology_skeleton(spec.seed, seed_card.content, plan, scale)
    _check_global_refs(plan, graph, visible)
    _budget_hints(plan, visible, scale)
    return envelope("G2", plan, [seed_card.content_hash, truth.content_hash], response)
