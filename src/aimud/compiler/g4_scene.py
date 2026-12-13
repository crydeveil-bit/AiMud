"""G4 单场景展开与合同校验，所有输入均为上游冻结数据。"""

from collections import Counter
from itertools import combinations

from pydantic import ValidationError

from aimud.compiler.common import GateError, envelope, invoke
from aimud.contracts import issues
from aimud.contracts.conditions import (
    CondAll,
    CondAtScene,
    CondFlag,
    Condition,
    CondTrue,
    knowledge_polarity,
    referenced_ids,
)
from aimud.contracts.effects import (
    AdvanceAct,
    Effect,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GiveItem,
    GrantKnowledge,
    MoveTo,
    SetFlag,
)
from aimud.contracts.enums import EventKind, Repeat, SceneKind
from aimud.contracts.ids import is_local_id, local_scene_slug, scene_slug
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import (
    DraftAction,
    DraftEvent,
    DraftOutcomeBlock,
    DraftQualities,
    DraftSceneText,
    G3Artifact,
    LayerEnvelope,
    MacroPlan,
    SceneContract,
    SceneExpansion,
)
from aimud.contracts.truth import Truth
from aimud.validator.static import _effect_refs


def _variables(qualities: DraftQualities) -> dict[str, str | None]:
    return {
        q.id: q.act
        for q in (
            *qualities.knowledge,
            *qualities.flags,
            *qualities.progress,
            *qualities.items,
            *qualities.tiered,
        )
    }


class SceneScope:
    """同一场景的 G4 结构引用与 G5 文本条件使用相同的可见域。"""

    def __init__(
        self, expansion: SceneExpansion, contract: SceneContract, macro: MacroPlan, g3: G3Artifact
    ):
        self.scene = contract.scene
        self.scenes = {c.scene: c for c in g3.contracts}
        self.acts = {a.id: a for a in macro.acts}
        if contract.act not in self.acts:
            raise GateError(issues.E_REF_MISSING, "未声明的幕", self.scene, contract.act)
        self.act = self.acts[contract.act]
        global_vars = _variables(macro.global_qualities)
        local = _variables(expansion.local_qualities)
        self.known = global_vars.keys() | local.keys()
        self.visible = {k for k, act in global_vars.items() if act in (contract.act, None)}
        self.visible.update(local)
        for previous in macro.acts:
            if previous.order + 1 == self.act.order:
                self.visible.update(previous.interface_vars)
        self.tiers = {v.id for v in macro.global_qualities.tiered}
        self.allowed_tiered = set(contract.budgets.allowed_tiered)
        self.endings = {
            e.id: {
                key
                for variant in e.text_variants
                if variant.when
                for key in referenced_ids(variant.when)
                if not key.startswith("SC_")
            }
            for e in macro.endings
        }
        self.hooks = {h.grants_item for h in macro.entry_hooks}

    def check_ref(self, ref: str, *, budget: bool = False) -> None:
        if ref.startswith("SC_"):
            target = self.scenes.get(ref)
            if target is None:
                raise GateError(issues.E_REF_MISSING, "场景不存在", self.scene, ref)
            if target.act != self.act.id:
                raise GateError(issues.E_ACT_SCOPE, "场景不在本幕", self.scene, ref)
            return
        if is_local_id(ref) and local_scene_slug(ref) != scene_slug(self.scene):
            raise GateError(issues.E_LOCAL_SCOPE, "越界引用局部变量", self.scene, ref)
        if ref not in self.known:
            raise GateError(issues.E_REF_MISSING, "变量未声明", self.scene, ref)
        if ref not in self.visible:
            raise GateError(issues.E_ACT_SCOPE, "变量不在本幕可见域", self.scene, ref)
        if budget and ref in self.tiers and ref not in self.allowed_tiered:
            raise GateError(issues.E_DIM_LIMIT, "使用合同未分配的档位", self.scene, ref)

    def condition(
        self, cond: Condition | None, *, positive: bool = False, budget: bool = False
    ) -> None:
        if cond is None:
            return
        for ref in sorted(referenced_ids(cond)):
            self.check_ref(ref, budget=budget)
        if positive:
            for key, polarity in knowledge_polarity(cond):
                if not polarity:
                    raise GateError(issues.E_POLARITY, "状态转移条件含负极性知识", self.scene, key)


def _requires(cond: Condition | None, gate: Condition) -> bool:
    """门槛必须直接生效，不能只出现在任一分支或否定下。"""
    return cond == gate or (
        isinstance(cond, CondAll) and any(_requires(arg, gate) for arg in cond.args)
    )


def _check_block(
    scope: SceneScope,
    contract: SceneContract,
    block: DraftOutcomeBlock | DraftEvent,
    g3: G3Artifact,
    owner: str,
) -> None:
    for variant in block.text:
        scope.condition(variant.when, budget=True)
    tags = [tag.var for tag in block.cost_tags] + [tag.var for tag in block.disposition_tags]
    if len(tags) > 4:
        raise GateError(issues.E_QUERY_LIMIT, "单块标签超过四项", owner)
    for tag in tags:
        scope.check_ref(tag, budget=True)
    for ref in _effect_refs(block.effects, owner, scene_slug(contract.scene)):
        if ref.id.startswith(("KN_", "FL_", "PG_", "IT_")):
            scope.check_ref(ref.id)
    for effect in block.effects:
        if isinstance(effect, GiveItem) and effect.var in scope.hooks:
            raise GateError(issues.E_HOOK_DEF, "禁止生成钩子物品", owner, effect.var)
        if isinstance(effect, EndScenario):
            if effect.ending not in scope.endings:
                raise GateError(issues.E_REF_MISSING, "结局不存在", owner, effect.ending)
            for var in sorted(scope.endings[effect.ending]):
                scope.check_ref(var)
        if isinstance(effect, MoveTo | EnterInterrupt):
            scope.check_ref(effect.scene)
            if isinstance(effect, EnterInterrupt) and contract.kind == SceneKind.interrupt:
                raise GateError(issues.E_NESTED_INTERRUPT, "禁止嵌套打断", owner)
            if (scope.scenes[effect.scene].kind == SceneKind.interrupt) != isinstance(
                effect, EnterInterrupt
            ):
                raise GateError(
                    issues.E_STRUCTURE, "移动效果与目标场景类型不符", owner, effect.scene
                )
        if isinstance(effect, ExitInterrupt) and contract.kind != SceneKind.interrupt:
            raise GateError(issues.E_INTERRUPT_EXIT, "普通场景不能退出打断", owner)
        if isinstance(effect, AdvanceAct):
            target = scope.acts.get(effect.act)
            entry = scope.scenes.get(effect.entry)
            if (
                target is None
                or target.order != scope.act.order + 1
                or entry is None
                or entry.act != target.id
                or entry.kind != SceneKind.normal
                or effect.entry
                not in (
                    g3.bound_macro.entry_slot_bindings.get(s.slot_id) for s in target.entry_slots
                )
            ):
                raise GateError(
                    issues.E_ACT_ADVANCE, "只能换至下一幕已绑定的入口", owner, effect.entry
                )


def _check_exits(expansion: SceneExpansion, contract: SceneContract) -> None:
    routes = {(e.target_scene, e.advances_act) for e in contract.exits}
    fulfilled: set[int] = set()
    sources: list[tuple[DraftAction | DraftEvent, list[Effect]]] = [
        (a, b.effects) for a in expansion.actions for _, b in a.outcomes
    ]
    sources.extend((event, event.effects) for event in expansion.local_events)
    for source, effects in sources:
        for effect in effects:
            if isinstance(effect, MoveTo | EnterInterrupt):
                target, act = effect.scene, None
            elif isinstance(effect, AdvanceAct):
                target, act = effect.entry, effect.act
            else:
                continue
            if (target, act) not in routes:
                raise GateError(issues.E_STRUCTURE, "擅自新增场景出口", source.id, target)
            conditions = (
                [source.visible_when, source.enabled_when]
                if isinstance(source, DraftAction)
                else [source.when]
            )
            for i, route in enumerate(contract.exits):
                if (target, act) != (route.target_scene, route.advances_act):
                    continue
                gate = route.gate_condition
                if gate is not None and not any(_requires(c, gate) for c in conditions):
                    raise GateError(issues.E_STRUCTURE, "出口缺少合同门槛", source.id, target)
                if isinstance(source, DraftAction):
                    fulfilled.add(i)
    for i, route in enumerate(contract.exits):
        if i not in fulfilled:
            raise GateError(
                issues.E_STRUCTURE, "未兑现移动行为", contract.scene, route.target_scene
            )
    for duty in contract.must_gate:
        if not any(
            _requires(cond, duty.condition)
            for a in expansion.actions
            for cond in (a.visible_when, a.enabled_when)
        ):
            raise GateError(
                issues.E_STRUCTURE, "缺少合同指定门槛", contract.scene, duty.target_description
            )


def _grants(block: DraftOutcomeBlock | DraftEvent) -> set[str]:
    return {
        e.k if isinstance(e, GrantKnowledge) else e.var
        for e in block.effects
        if isinstance(e, GrantKnowledge | GiveItem)
    }


def _check_provision(expansion: SceneExpansion, contract: SceneContract) -> None:
    # 每个不同的 independent_group 需要一个独立来源，同一行动的多个结果最多算一条。
    groups: dict[str, dict[int, bool]] = {}
    for duty in contract.must_provide:
        needs = groups.setdefault(duty.target_id, {})
        needs[duty.independent_group] = duty.survival_safe or needs.get(
            duty.independent_group, False
        )
    for target, requirements in groups.items():
        paths: list[tuple[set[str], bool]] = []
        for action in expansion.actions:
            hits = [target in _grants(block) for _, block in action.outcomes]
            if any(hits):
                gates = {
                    ref
                    for cond in (action.visible_when, action.enabled_when)
                    if cond is not None
                    for ref in referenced_ids(cond)
                    if ref.startswith(("KN_", "PG_", "IT_", "FL_"))
                }
                paths.append((gates, all(hits)))
        for event in expansion.local_events:
            if event.when is not None and target in _grants(event):
                gates = {
                    ref
                    for ref in referenced_ids(event.when)
                    if ref.startswith(("KN_", "PG_", "IT_", "FL_"))
                }
                paths.append((gates, True))
        safe = sum(requirements.values())
        if not any(
            sum(path[1] for path in subset) >= safe
            and all(a[0].isdisjoint(b[0]) for a, b in combinations(subset, 2))
            for subset in combinations(paths, len(requirements))
        ):
            raise GateError(issues.E_REDUNDANCY, "缺少独立途径或保底授予", contract.scene, target)


def _check_choices(expansion: SceneExpansion, contract: SceneContract, macro: MacroPlan) -> None:
    plans = {cp.id: cp for cp in macro.choice_points}
    actions = {a.id: a for a in expansion.actions}
    cursor = 0
    used: set[str] = set()
    for cp_id in contract.choice_points:
        plan = plans.get(cp_id)
        if plan is None or plan.act != contract.act:
            raise GateError(issues.E_CP_CANDIDATES, "抉择点不属于当前幕", contract.scene, cp_id)
        candidates = expansion.choice_candidates[cursor : cursor + len(plan.candidates)]
        cursor += len(plan.candidates)
        if Counter((c.value, c.is_correct) for c in candidates) != Counter(
            (c.value, c.is_correct) for c in plan.candidates
        ):
            raise GateError(
                issues.E_CP_CANDIDATES, "候选值或正确项与计划不符", contract.scene, cp_id
            )
        uniform = None
        consequences = []
        for candidate in candidates:
            if candidate.action not in actions or candidate.action in used:
                raise GateError(
                    issues.E_CP_CANDIDATES, "候选行为缺失或复用", cp_id, candidate.action
                )
            used.add(candidate.action)
            action = actions[candidate.action]
            shape = (
                action.visible_when,
                action.enabled_when,
                action.repeat,
                action.time_cost,
                action.check,
            )
            if (uniform is not None and uniform != shape) or not (
                isinstance(action.visible_when, CondAll)
                and any(
                    isinstance(c, CondFlag) and c.var == plan.consume_flag and not c.value
                    for c in action.visible_when.args
                )
            ):
                raise GateError(issues.E_CP_UNIFORM, "候选门控或代价不一致", cp_id, action.id)
            uniform = shape
            # 档位变化也可能触发跨档事件；文案差异不改变可达性。
            consequences.append(
                [
                    (outcome, block.effects, block.cost_tags, block.disposition_tags)
                    for outcome, block in action.outcomes
                ]
            )
            for _, block in action.outcomes:
                if not any(
                    isinstance(e, EndScenario)
                    or (isinstance(e, SetFlag) and e.var == plan.consume_flag and e.value)
                    for e in block.effects
                ):
                    raise GateError(issues.E_CP_CONSUME, "候选未消费本题", cp_id, action.id)
        if plan.stage == "mid" and all(c == consequences[0] for c in consequences):
            raise GateError(
                issues.E_CP_MID_NO_EFFECT,
                "中段候选所有结果同效。保留统一门控和消费标记，让正误分支触发不同事件或改变可达场景",
                contract.scene,
                cp_id,
            )
    if cursor != len(expansion.choice_candidates):
        raise GateError(issues.E_CP_CANDIDATES, "多余候选", contract.scene)


def validate_expansion(
    expansion: SceneExpansion, contract: SceneContract, macro: MacroPlan, g3: G3Artifact
) -> None:
    scene = contract.scene
    if expansion.scene != scene:
        raise GateError(issues.E_LOCAL_SCOPE, "展开场景与合同不符", scene, expansion.scene)
    scope = SceneScope(expansion, contract, macro, g3)
    local = expansion.local_qualities
    seen: set[str] = set()
    ids = [a.id for a in expansion.actions] + [e.id for e in expansion.local_events]
    ids.extend(
        q.id for q in (*local.knowledge, *local.flags, *local.progress, *local.items, *local.tiered)
    )
    for identifier in ids:
        if local_scene_slug(identifier) != scene_slug(scene):
            expected = scene_slug(scene)
            raise GateError(
                issues.E_LOCAL_SCOPE,
                f"局部编号必须使用本场景前缀 {expected}__"
                f"（原样保留 SC_ 后的下划线，例如 AC_{expected}__xxx）",
                scene,
                identifier,
            )
        if identifier in seen:
            raise GateError(issues.E_ID_DUP, "场景内定义重复", scene, identifier)
        seen.add(identifier)
    if any(k.summary_of for k in local.knowledge):
        raise GateError(issues.E_SUMMARY_DEF, "摘要必须由 G2 全局声明", scene)
    for knowledge in local.knowledge:
        if any(f not in contract.related_facts for f in knowledge.fact_refs):
            raise GateError(issues.E_REF_MISSING, "局部知识引用未提供的事实", scene, knowledge.id)
    budgets = contract.budgets
    once = sum(
        a.repeat == Repeat.once
        and any(b.effects or b.cost_tags or b.disposition_tags for _, b in a.outcomes)
        for a in expansion.actions
    )
    violations = []
    count = len(expansion.actions)
    if not budgets.min_actions <= count <= budgets.max_actions:
        violations.append(f"actions={count}，允许 {budgets.min_actions}..{budgets.max_actions}")
    for name, actual, limit in (
        ("effectful_once", once, budgets.max_effectful_once),
        ("local_knowledge", len(local.knowledge), budgets.max_local_knowledge),
        ("local_flags", len(local.flags), budgets.max_local_flags),
    ):
        if actual > limit:
            violations.append(f"{name}={actual} > max_{name}={limit}")
    if len(local.progress) > 1:
        violations.append(f"local_progress={len(local.progress)} > 1")
    if violations:
        raise GateError(issues.E_DIM_LIMIT, "场景预算不符：" + "；".join(violations), scene)
    try:
        DraftSceneText(
            first_visit=expansion.first_visit_variants, revisit=expansion.revisit_variants
        )
    except ValidationError as exc:
        raise GateError(issues.E_VARIANT_DEFAULT, "首访或重访默认变体错误", scene) from exc
    for variant in expansion.first_visit_variants + expansion.revisit_variants:
        scope.condition(variant.when, budget=True)
    for ev in expansion.local_events:
        if (
            ev.kind != EventKind.conditional
            or not isinstance(ev.when, CondAll)
            or not any(isinstance(c, CondAtScene) and c.scene == scene for c in ev.when.args)
        ):
            raise GateError(
                issues.E_LOCAL_EVENT_SCOPE, "局部事件须由本场景 at_scene 限定", scene, ev.id
            )
        scope.condition(ev.when, positive=True, budget=True)
        _check_block(scope, contract, ev, g3, ev.id)
    always = False
    for action in expansion.actions:
        time = scope.act.time
        if action.time_cost > min(budgets.max_time_cost, time.ticks * time.steps_per_tick):
            raise GateError(issues.E_TIME_COST, "行为超出耗时预算", scene, action.id)
        # DraftAction 在 V2 已保证唯一的零耗时行为是纯展示。
        scope.condition(action.visible_when, positive=action.time_cost != 0, budget=True)
        scope.condition(action.enabled_when, positive=True, budget=True)
        for variant in action.label:
            scope.condition(variant.when, budget=True)
        available = (
            isinstance(action.visible_when, CondTrue)
            and action.enabled_when is None
            and action.repeat == Repeat.repeatable
            and action.time_cost >= 1
        )
        for _, block in action.outcomes:
            _check_block(scope, contract, block, g3, action.id)
            if any(isinstance(e, EnterInterrupt) for e in block.effects):
                available = False
            if contract.kind == SceneKind.interrupt:
                if not block.effects or not isinstance(
                    block.effects[-1], ExitInterrupt | MoveTo | EndScenario | AdvanceAct
                ):
                    raise GateError(
                        issues.E_INTERRUPT_EXIT, "打断行为未以合法退出收尾", scene, action.id
                    )
                if not isinstance(block.effects[-1], ExitInterrupt):
                    available = False
        always |= available
    if not always:
        code = (
            issues.E_INTERRUPT_NO_EXIT
            if contract.kind == SceneKind.interrupt
            else issues.E_NO_ALWAYS_ACTION
        )
        raise GateError(code, "场景缺少恒可用行为或打断出口", scene)
    _check_exits(expansion, contract)
    _check_provision(expansion, contract)
    _check_choices(expansion, contract, macro)


def generate_scene(
    scene: str,
    truth: LayerEnvelope[Truth],
    macro: LayerEnvelope[MacroPlan],
    g3: LayerEnvelope[G3Artifact],
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
) -> LayerEnvelope[SceneExpansion]:
    contract = next((c for c in g3.content.contracts if c.scene == scene), None)
    if contract is None:
        raise GateError(issues.E_REF_MISSING, "G3 未分配场景", scene)
    plan = macro.content
    related = set(contract.related_facts)
    facts = [f for f in truth.content.facts if f.id in related]
    entities = {f.entity for f in facts} | set(contract.interactables)
    act = next((a for a in plan.acts if a.id == contract.act), None)
    if act is None:
        raise GateError(issues.E_REF_MISSING, "场景引用未声明的幕", scene, contract.act)
    total = act.time.ticks * act.time.steps_per_tick
    payload = {
        "contract": contract,
        "survival": plan.survival,
        "mid_consume_flags": [
            cp.consume_flag for cp in plan.choice_points if cp.act == act.id and cp.stage == "mid"
        ],
        "conditional_events": [
            {"id": e.id, "when": e.when}
            for e in g3.content.bound_macro.bound_global_events
            if e.act == act.id and e.kind == EventKind.conditional
        ],
        "facts": facts,
        "entities": [e for e in truth.content.entities if e.id in entities],
        "global_qualities": plan.global_qualities,
        "choice_points": [c for c in plan.choice_points if c.id in contract.choice_points],
        "acts": plan.acts,
        "endings": plan.endings,
        "entry_hooks": plan.entry_hooks,
        "targets": {
            c.scene: c.kind
            for c in g3.content.contracts
            if any(e.target_scene == c.scene for e in contract.exits)
        },
    }
    # 单场景看不到其他场景的实际入口门槛和耗时，只提示可行窗口，由 M2 判定。
    if len(plan.acts) == 1 and total >= 10:
        payload["timing_guidance"] = (
            f"本幕共 {total} 步，真结局最早耗时须在 {(2 * total + 4) // 5}–{3 * total // 4} 步。"
            "终局候选和安全出口需防止早通关，保证安全的最短路线目标至少 8 回合。"
        )
    reply = invoke(
        SceneExpansion,
        "G4",
        "mid",
        "scene",
        payload,
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
    )
    validate_expansion(reply.parsed, contract, plan, g3.content)
    return envelope(
        "G4", reply.parsed, [truth.content_hash, macro.content_hash, g3.content_hash], reply
    )
