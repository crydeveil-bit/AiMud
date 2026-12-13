"""幕归属、可见性、摘要与每幕计数（C0-v2 §3、§11）。

V3 需要处理重复 ID、未放置的 tick 和缺失的场景。这里收集可能生效的幕，
避免在引用尚未校验时调用假定剧本合法的 build_index。
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator

from aimud.contracts import issues as codes
from aimud.contracts.archetypes.investigation import infer_closure
from aimud.contracts.conditions import CondAll, CondHas
from aimud.contracts.config import ScaleConfig
from aimud.contracts.effects import (
    AdvanceAct,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GrantKnowledge,
    MoveTo,
)
from aimud.contracts.enums import EventKind, Repeat, Severity, TriggerMode
from aimud.contracts.ids import is_local_id, local_scene_slug
from aimud.contracts.issues import Issue
from aimud.contracts.scenario import Event, OutcomeBlock, Scenario


def v3_issue(code: str, message: str, refs: Iterable[str] = ()) -> Issue:
    return Issue(
        code=code, severity=Severity.error, message=message, refs=list(refs), trace=None, layer="V3"
    )


def blocks(sc: Scenario) -> Iterator[tuple[str, OutcomeBlock | Event]]:
    """按声明顺序访问全部结果块和事件，每个块保留其所属对象 ID。"""
    for scene in sc.scenes:
        for action in scene.actions:
            for _, block in action.outcomes:
                yield action.id, block
    for event in sc.events:
        yield event.id, event


class ActScopes:
    def __init__(self, sc: Scenario) -> None:
        acts = sc.structure.acts
        self.by_id = {a.id: a for a in acts}
        self.scene_act = {s.id: s.act for s in sc.scenes}
        self.visible: dict[str, set[str]] = {}
        self.applies: dict[str, set[str]] = defaultdict(set)
        self.owner: dict[str, str | None] = {}
        by_order = {a.order: a for a in acts}
        q = sc.qualities
        tiered = {v.id for v in q.tiered}
        variables = (*q.knowledge, *q.progress, *q.items, *q.flags)
        for var in (*variables, *sc.events):
            slug = local_scene_slug(var.id)
            self.owner[var.id] = self.scene_act.get(f"SC_{slug}") if slug else var.act
        for act in acts:
            own = {v.id for v in variables if self.owner[v.id] == act.id}
            previous = by_order.get(act.order - 1)
            incoming = set(previous.interface_vars) if previous else set()
            self.visible[act.id] = own | incoming | tiered
            for cell in act.clock.ticks:
                for eid in cell.events:
                    self.applies[eid].add(act.id)
        for scene in sc.scenes:
            self.applies[scene.id].add(scene.act)
            for action in scene.actions:
                self.applies[action.id].add(scene.act)
        for overlay in sc.overlays:
            if overlay.scene in self.scene_act:
                self.applies[overlay.id].add(self.scene_act[overlay.scene])
        for event in sc.events:
            if event.kind == EventKind.tier_cross:
                self.applies[event.id].update(self.by_id)
            elif (owner := self.owner[event.id]) is not None:
                self.applies[event.id].add(owner)
        # 结局的可见性取所有引用处的交集，包括不可达的引用。
        for obj, block in blocks(sc):
            for effect in block.effects:
                if isinstance(effect, EndScenario):
                    self.applies[effect.ending].update(self.applies[obj])


def check_act_scope(
    sc: Scenario, scope: ActScopes, variable_refs: Iterable[tuple[str, str]]
) -> list[Issue]:
    out: list[Issue] = []
    tiered = {v.id for v in sc.qualities.tiered}
    last = len(sc.structure.acts) - 1
    for act in sc.structure.acts:
        allowed = scope.visible[act.id] - tiered if act.order != last else set()
        illegal = sorted(set(act.interface_vars) - allowed)
        if illegal:
            out.append(
                v3_issue(codes.E_ACT_SCOPE, f"{act.id} 的接口含不可传递的变量", [act.id, *illegal])
            )

    for obj, var in dict.fromkeys(variable_refs):
        for act_id in sorted(scope.applies.get(obj, ())):
            if act_id in scope.visible and var not in scope.visible[act_id]:
                out.append(
                    v3_issue(
                        codes.E_ACT_SCOPE,
                        f"{obj} 在 {act_id} 引用了不可见变量 {var}",
                        [obj, var, act_id],
                    )
                )
    for cp in sc.structure.archetype_data.choice_points:
        if cp.scene in scope.scene_act:
            act_id = scope.scene_act[cp.scene]
            hidden = sorted(infer_closure(sc, cp) - scope.visible.get(act_id, set()))
            if hidden:
                out.append(
                    v3_issue(
                        codes.E_ACT_SCOPE,
                        f"{cp.id} 的推理依赖在 {act_id} 不可见",
                        [cp.id, act_id, *hidden],
                    )
                )

    for obj, block in blocks(sc):
        sources = scope.applies[obj]
        cross = isinstance(block, Event) and block.kind == EventKind.tier_cross
        if len(block.cost_tags) + len(block.disposition_tags) > 4:
            out.append(
                v3_issue(codes.E_QUERY_LIMIT, f"{obj} 的一个结果块或事件标签数超过 4", [obj])
            )
        for effect in block.effects:
            if (
                cross
                and last > 0
                and isinstance(effect, MoveTo | EnterInterrupt | ExitInterrupt | AdvanceAct)
            ):
                out.append(v3_issue(codes.E_ACT_SCOPE, f"多幕跨档事件 {obj} 含空间效果", [obj]))
            elif (
                isinstance(effect, MoveTo | EnterInterrupt)
                and effect.scene in scope.scene_act
                and sources - {scope.scene_act[effect.scene]}
            ):
                out.append(
                    v3_issue(
                        codes.E_ACT_SCOPE,
                        f"{obj} 跨幕移动到 {effect.scene}",
                        [obj, effect.scene],
                    )
                )
            if isinstance(effect, AdvanceAct):
                target = scope.by_id.get(effect.act)
                if (
                    cross
                    or not target
                    or effect.entry not in target.entry_scenes
                    or not sources
                    or any(
                        src not in scope.by_id or scope.by_id[src].order + 1 != target.order
                        for src in sorted(sources)
                    )
                ):
                    out.append(
                        v3_issue(
                            codes.E_ACT_ADVANCE,
                            f"{obj} 只能换至下一幕的指定入口",
                            [obj, effect.act, effect.entry],
                        )
                    )
    return out


def check_summaries(sc: Scenario, scope: ActScopes) -> list[Issue]:
    out: list[Issue] = []
    knowledge = {k.id: k for k in sc.qualities.knowledge}
    grants: dict[str, list[OutcomeBlock | Event]] = defaultdict(list)
    for _, block in blocks(sc):
        for effect in block.effects:
            if isinstance(effect, GrantKnowledge):
                grants[effect.k].append(block)
    seen: set[frozenset[str]] = set()
    for k in sc.qualities.knowledge:
        if not k.summary_of:
            continue
        materials = frozenset(k.summary_of)
        facts = {f for x in k.summary_of if x in knowledge for f in knowledge[x].fact_refs}
        if (
            k.act is None
            or len(materials) < 2
            or len(materials) != len(k.summary_of)
            or materials in seen
            or not materials <= scope.visible.get(k.act, set())
            or any(
                is_local_id(x) or x not in knowledge or knowledge[x].summary_of
                for x in k.summary_of
            )
            or not set(k.fact_refs) <= facts
        ):
            out.append(
                v3_issue(
                    codes.E_SUMMARY_DEF,
                    f"{k.id} 的归属、材料集合或事实不合法",
                    [k.id, *k.summary_of],
                )
            )
        seen.add(materials)
        writers = grants[k.id]
        event = writers[0] if len(writers) == 1 else None
        if not (
            isinstance(event, Event)
            and event.kind == EventKind.conditional
            and event.act == k.act
            and not is_local_id(event.id)
            and event.trigger_mode == TriggerMode.once
            and isinstance(event.when, CondAll)
            and event.when.args == [CondHas(op="has", k=x) for x in k.summary_of]
            and len(event.effects) == 1
            and not event.cost_tags
            and not event.disposition_tags
        ):
            out.append(
                v3_issue(codes.E_SUMMARY_DEF, f"{k.id} 需要唯一的同幕全局一次性摘要事件", [k.id])
            )
    return out


def check_dimensions(sc: Scenario, scale: ScaleConfig, scope: ActScopes) -> list[Issue]:
    out: list[Issue] = []
    q = sc.qualities

    def check(name: str, n: int, limit: int | tuple[int, int], act_id: str | None = None) -> None:
        lo, hi = (0, limit) if isinstance(limit, int) else limit
        if not lo <= n <= hi:
            refs = [name, act_id] if act_id else [name]
            out.append(v3_issue(codes.E_DIM_LIMIT, f"{name} = {n}，应在 [{lo}, {hi}] 内", refs))

    check("scenes", len(sc.scenes), scale.scenes)
    check("actions", sum(len(s.actions) for s in sc.scenes), scale.actions)
    check("acts", len(sc.structure.acts), scale.acts)
    check("tiered_vars", len(q.tiered), scale.max_tiered_vars)
    check("knowledge", len(q.knowledge), scale.max_knowledge)
    check(
        "entry_bindings",
        sum(t.entry_binding is not None for t in q.tiered),
        scale.max_entry_bindings,
    )

    knowledge_ids = {k.id for k in q.knowledge}
    flags = Counter((scope.owner[f.id], f.reversible) for f in q.flags)
    effectful = Counter(
        s.act
        for s in sc.scenes
        for a in s.actions
        if a.repeat == Repeat.once
        and any(b.effects or b.cost_tags or b.disposition_tags for _, b in a.outcomes)
    )
    for act in sc.structure.acts:
        aid = act.id
        check("ticks", act.time.ticks, scale.ticks_per_act, aid)
        check("total_steps", act.total_steps, scale.max_steps_per_act, aid)
        check("irreversible_flags", flags[aid, False], scale.max_irreversible_flags, aid)
        check("reversible_flags", flags[aid, True], scale.max_reversible_flags, aid)
        check("effectful_once", effectful[aid], scale.max_effectful_once, aid)
        check(
            "knowledge", len(scope.visible[aid] & knowledge_ids), scale.max_knowledge_per_act, aid
        )
        n = len(set(act.interface_vars))
        check("interface_vars", n, scale.max_interface_vars, aid)
        if n > scale.max_interface_vars:
            out.append(
                v3_issue(
                    codes.E_ACT_SCOPE, f"{aid} 的接口超过上限 {scale.max_interface_vars}", [aid]
                )
            )
    return out
