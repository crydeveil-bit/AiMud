"""G3 代码构造出口、职责、预算与绑定，模型仅补充场景语义。"""

import itertools
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from random import Random

from pydantic import ValidationError

from aimud.archetypes.planning import required_redundancy, verify_contract_redundancy
from aimud.compiler.common import GateError, envelope, invoke
from aimud.contracts import issues
from aimud.contracts.config import ScaleConfig
from aimud.contracts.constants import ContractModel
from aimud.contracts.effects import AdvanceAct
from aimud.contracts.enums import EventKind, SceneKind, ToneBeat
from aimud.contracts.ids import EntityId, FactId, SceneId
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import (
    ActPlan,
    BoundMacroRefs,
    DraftEnding,
    DraftEvent,
    ExitSpec,
    G3Artifact,
    GenSpec,
    LayerEnvelope,
    MacroPlan,
    ProvideDuty,
    SceneBudgets,
    SceneContract,
    SeedCard,
)
from aimud.contracts.text import Text, text_length
from aimud.contracts.truth import Truth
from aimud.text_gates.code_gates import FORBIDDEN_TERMS


def _fit(ranges: list[tuple[int, int]], limits: tuple[int, int]) -> list[tuple[int, int]]:
    """把全剧剩余空间分给各幕，保证任意幕内取值组合仍落在全剧范围内。"""
    low = [a for a, _ in ranges]
    high = [min(b, limits[1]) for _, b in ranges]
    if any(a > b for a, b in ranges) or sum(low) > limits[1] or sum(high) < limits[0]:
        raise GateError(issues.E_DIM_LIMIT, "各幕预算无法满足全剧规模")
    while sum(low) < limits[0]:
        i = min((i for i in range(len(low)) if low[i] < high[i]), key=low.__getitem__)
        low[i] += 1
    while sum(high) > limits[1]:
        i = max((i for i in range(len(high)) if low[i] < high[i]), key=high.__getitem__)
        high[i] -= 1
    return list(zip(low, high, strict=True))


def _exits(space: str, normal: list[str], interrupt: str | None) -> dict[str, list[ExitSpec]]:
    """先建双向生成树，再加入环边或开放区的跨点连边。"""
    graph: dict[str, list[ExitSpec]] = {name: [] for name in normal}

    def link(left: int, right: int) -> None:
        for a, b in ((left, right), (right, left)):
            edge = ExitSpec(target_scene=normal[b])
            if a != b and edge not in graph[normal[a]]:
                graph[normal[a]].append(edge)

    for i in range(1, len(normal)):
        if space == "hub_spoke":
            link(0, i)
        elif space == "layered":
            link((i - 1) // 2, i)
        else:
            link(i - 1, i)
    if space in ("ring", "open"):
        link(0, len(normal) - 1)
    if space == "open":
        for i in range(len(normal)):
            link(i, (i + 2) % len(normal))
    if interrupt:
        graph[normal[min(2, len(normal) - 1)]].append(ExitSpec(target_scene=interrupt))
        # 打断场景以 exit_interrupt 返回真实来源，不能写死 move_to。
        graph[interrupt] = []
    return graph


def _scene_binder(bindings: dict[str, str], owners: Iterable[str]) -> Callable[[object], object]:
    aliases = {scene: scene for scene in owners}
    for slot, scene in bindings.items():
        ref = slot if slot.startswith("SC_") else f"SC_{slot}"
        if aliases.setdefault(ref, scene) != scene:
            raise GateError(issues.E_ID_DUP, "入口占位与其他场景冲突", ref)

    def bind(value: object) -> object:
        # effects、when 与文本变体条件都可能持有场景引用。
        if isinstance(value, list):
            return [bind(item) for item in value]
        if isinstance(value, dict):
            result: dict[str, object] = {}
            for key, item in value.items():
                if key in ("entry", "scene") and isinstance(item, str):
                    if item not in aliases:
                        raise GateError(issues.E_REF_MISSING, "未声明的场景或入口槽", item)
                    result[key] = aliases[item]
                else:
                    result[key] = bind(item)
            return result
        return value

    return bind


def bind_endings(
    plan: MacroPlan, bindings: dict[str, str], scenes: Iterable[str]
) -> list[DraftEnding]:
    bind = _scene_binder(bindings, scenes)
    endings = []
    for ending in plan.endings:
        raw = ending.model_dump(mode="json", by_alias=True, exclude={"brief"})
        raw["text"] = bind(raw.pop("text_variants"))
        endings.append(DraftEnding.model_validate(raw))
    return endings


def _bind_events(
    plan: MacroPlan, bindings: dict[str, str], owners: dict[str, str]
) -> list[DraftEvent]:
    bind = _scene_binder(bindings, owners)
    orders = {act.id: act.order for act in plan.acts}
    events = []
    for event in plan.global_events:
        raw = event.model_dump(mode="json", by_alias=True)
        raw["text"] = raw.pop("text_variants")
        # G2 格事件用 act 标注所属幕，M1 由 clock.ticks 反查，不重复写入。
        if event.kind == EventKind.tick:
            raw.pop("act")
        try:
            bound = DraftEvent.model_validate(bind(raw))
        except ValidationError as exc:
            code = issues.issue_code_for(exc.errors(include_input=False)[0]["type"])
            message = {
                issues.E_EVENT_DEF: "conditional 必填 when 和 trigger_mode，其他类型均留空",
                issues.E_EFFECT_AFTER_END: "终止效果必须是 effects 的最后一项",
                issues.E_TERMINAL_TAGS: "终止效果禁止附带代价或态度标签",
            }.get(code, "绑定后的全局事件无效")
            raise GateError(code, message, event.id) from exc
        for effect in bound.effects:
            if isinstance(effect, AdvanceAct) and (
                event.act is None
                or event.act not in orders
                or orders.get(effect.act) != orders[event.act] + 1
                or effect.entry not in bindings.values()
                or owners[effect.entry] != effect.act
            ):
                raise GateError(
                    issues.E_ACT_ADVANCE, "换幕须绑定下一幕入口", event.id, effect.entry
                )
        events.append(bound)
    return events


def _quota(total: int, count: int, index: int) -> int:
    return total // count + int(index < total % count)


def _contracts(
    act: ActPlan,
    plan: MacroPlan,
    scale: ScaleConfig,
    actions: tuple[int, int],
    graph: dict[str, list[ExitSpec]],
    normal: list[str],
    required: dict[str, int],
    safe: set[str],
    local_knowledge: int,
) -> list[SceneContract]:
    choices: dict[str, list[str]] = {s: [] for s in graph}
    counts: Counter[str] = Counter()
    for cp in plan.choice_points:
        if cp.act != act.id:
            continue
        # 中段题靠近入口，终局题取环的远端。多题时优先分散在不同普通场景。
        preferred = (len(normal) - 1) // 2 if cp.stage == "final" else 1
        slot = min(
            range(len(normal)), key=lambda i: (counts[normal[i]], (i - preferred) % len(normal))
        )
        scene = normal[slot]
        choices[scene].append(cp.id)
        counts[scene] += len(cp.candidates)

    duties: dict[str, list[ProvideDuty]] = {s: [] for s in graph}
    for key, minimum in required.items():
        # 先分散到不同场景，同场景的途径仍须拥有独立组。
        sites = sorted(normal, key=lambda s: (len(duties[s]), counts[s]))
        for group in range(minimum):
            duties[sites[group % len(sites)]].append(
                ProvideDuty(
                    kind="knowledge",
                    target_id=key,
                    independent_group=group,
                    survival_safe=key in safe and group == 0,
                )
            )

    # 首先保留出口、候选和独立授予的容量，再均摊剩余行为。
    floors = [
        max(1, len(graph[s]))
        + counts[s]
        + max(Counter(d.target_id for d in duties[s]).values(), default=0)
        for s in graph
    ]
    # 7 是同时可选数的目标上界，不是行为定义数的硬限制。先保留结构刚需。
    caps = [max(n, 7) for n in floors]
    if sum(caps) < actions[0]:
        # 总量不得削减。优先让消费后会消失的候选承接超额，且只分配必需的总量。
        caps = [max(n, 7 + counts[s]) for n, s in zip(floors, graph, strict=True)]
        if sum(caps) < actions[0]:
            caps = [actions[0]] * len(graph)
        actions = (actions[0], actions[0])
    budgets = _fit(list(zip(floors, caps, strict=True)), actions)
    contracts = []
    q = plan.global_qualities
    irr_left = max(
        0, scale.max_irreversible_flags - sum(f.act == act.id and not f.reversible for f in q.flags)
    )
    rev_left = max(
        0, scale.max_reversible_flags - sum(f.act == act.id and f.reversible for f in q.flags)
    )
    # G4 可自由选择局部标记的可逆性，两类额度都必须足够。
    local_flags = min(irr_left, rev_left)
    for i, scene in enumerate(graph):
        lo, hi = budgets[i]
        contracts.append(
            SceneContract(
                scene=scene,
                act=act.id,
                kind=SceneKind.normal if scene in normal else SceneKind.interrupt,
                exits=graph[scene],
                choice_points=choices[scene],
                must_provide=duties[scene],
                budgets=SceneBudgets(
                    min_actions=lo,
                    max_actions=hi,
                    max_effectful_once=_quota(scale.max_effectful_once, len(graph), i),
                    max_local_knowledge=_quota(local_knowledge, len(graph), i),
                    max_local_flags=_quota(local_flags, len(graph), i),
                    max_time_cost=act.time.steps_per_tick,
                    allowed_tiered=[v.id for v in q.tiered],
                ),
                expected_entry=act.entry_slots[i].purpose
                if i < len(act.entry_slots)
                else act.goal_seed,
                summary="",
                tone_beat=ToneBeat.setup,
                related_facts=[],
                interactables=[],
            )
        )
    return contracts


def bind_topology(
    macro: MacroPlan,
    scale: ScaleConfig,
    contracts: Sequence[SceneContract],
    bindings: dict[str, str],
) -> G3Artifact:
    """接受已分配的有向出口，按合法入口并集检查可达性。动态门槛仍由完整 M2 验证。"""
    scenes = {c.scene: c for c in contracts}
    acts = {a.id: a for a in macro.acts}
    slots = [slot.slot_id for a in macro.acts for slot in a.entry_slots]
    if (
        len(scenes) != len(contracts)
        or len(acts) != len(macro.acts)
        or len(set(slots)) != len(slots)
    ):
        raise GateError(issues.E_ID_DUP, "场景、幕或入口重复")
    if set(slots) != bindings.keys() or any(c.act not in acts for c in contracts):
        raise GateError(issues.E_REF_MISSING, "入口槽未完全绑定或场景所属幕不存在")
    if len(set(bindings.values())) != len(slots):
        raise GateError(issues.E_ACT_ADVANCE, "多个入口槽不能占用同一入口场景")
    if not scale.scenes[0] <= len(scenes) <= scale.scenes[1]:
        raise GateError(issues.E_DIM_LIMIT, "合同场景数不符合规模")
    if (
        sum(c.budgets.min_actions for c in contracts) < scale.actions[0]
        or sum(c.budgets.max_actions for c in contracts) > scale.actions[1]
    ):
        raise GateError(issues.E_DIM_LIMIT, "合同行为数不符合规模")
    for act in macro.acts:
        group = [c for c in contracts if c.act == act.id]
        if (
            not act.scene_budget[0] <= len(group) <= act.scene_budget[1]
            or sum(c.budgets.min_actions for c in group) < act.action_budget[0]
            or sum(c.budgets.max_actions for c in group) > act.action_budget[1]
        ):
            raise GateError(issues.E_DIM_LIMIT, "合同与宏观预算不符", act.id)
        if Counter(k for c in group for k in c.choice_points) != Counter(
            cp.id for cp in macro.choice_points if cp.act == act.id
        ):
            raise GateError(issues.E_CP_CANDIDATES, "抉择落位缺失或重复", act.id)
        if sum(c.kind == SceneKind.interrupt for c in group) > 1:
            raise GateError(issues.E_STRUCTURE, "每幕至多一个打断场景", act.id)
        pending = [bindings[slot.slot_id] for slot in act.entry_slots]
        if any(
            k not in scenes or scenes[k].act != act.id or scenes[k].kind != SceneKind.normal
            for k in pending
        ):
            raise GateError(issues.E_ACT_ADVANCE, "入口必须绑定本幕普通场景", act.id)
        seen: set[str] = set()
        while pending:
            source = pending.pop()
            if source in seen:
                continue
            seen.add(source)
            for edge in scenes[source].exits:
                target = scenes.get(edge.target_scene)
                if target is None:
                    raise GateError(issues.E_REF_MISSING, "未知出口", source, edge.target_scene)
                if edge.advances_act is not None:
                    if (
                        target.act != edge.advances_act
                        or acts[target.act].order != act.order + 1
                        or target.scene not in bindings.values()
                    ):
                        raise GateError(
                            issues.E_ACT_ADVANCE, "换幕出口须绑定下一幕入口", source, target.scene
                        )
                elif target.act != act.id:
                    raise GateError(issues.E_ACT_SCOPE, "幕内出口不可跨幕", source, target.scene)
                else:
                    pending.append(target.scene)
        missing = [c.scene for c in group if c.kind == SceneKind.normal and c.scene not in seen]
        if missing:
            raise GateError(issues.E_DEAD_SCENE, "没有合法入口能到达本幕普通场景", act.id, *missing)
    if problems := verify_contract_redundancy(contracts, required_redundancy(macro, scale)):
        raise GateError.from_issues(problems)
    owners = {c.scene: c.act for c in contracts}
    bind_endings(macro, bindings, owners)
    return G3Artifact(
        contracts=list(contracts),
        bound_macro=BoundMacroRefs(
            entry_slot_bindings=bindings, bound_global_events=_bind_events(macro, bindings, owners)
        ),
    )


def build_topology_skeleton(
    seed: int,
    seed_card: SeedCard,
    macro: MacroPlan,
    scale: ScaleConfig,
    *,
    directed: bool = False,
    interrupt_acts: Collection[str] | None = None,
) -> G3Artifact:
    acts = sorted(macro.acts, key=lambda a: a.order)
    if not scale.acts[0] <= len(acts) <= scale.acts[1]:
        raise GateError(issues.E_DIM_LIMIT, "幕数超限")
    if len(acts[0].entry_slots) != 1 or [a.order for a in acts] != list(range(len(acts))):
        raise GateError(issues.E_STRUCTURE, "起始入口须唯一，幕序须连续")
    scenes = _fit(
        [(max(a.scene_budget[0], len(a.entry_slots)), a.scene_budget[1]) for a in acts],
        scale.scenes,
    )
    actions = _fit([a.action_budget for a in acts], scale.actions)
    rng = Random(seed)
    bindings: dict[str, str] = {}
    normal: dict[str, list[str]] = {}
    graphs: dict[str, dict[str, list[ExitSpec]]] = {}
    if interrupt_acts is not None and not set(interrupt_acts).issubset(a.id for a in acts):
        raise GateError(issues.E_REF_MISSING, "指定打断场景的幕不存在")
    for act, (lo, hi), (minimum, _) in zip(acts, scenes, actions, strict=True):
        # 用全剧配平后的行为下限选场景，尽量每场 6 项，给 G4 留一项余量。
        preferred = min(hi, (minimum + 5) // 6)
        n = max(preferred, rng.randint(lo, hi))
        requested = interrupt_acts is not None and act.id in interrupt_acts
        if requested and n <= len(act.entry_slots):
            n += 1
            if n > hi:
                raise GateError(issues.E_DIM_LIMIT, "没有打断场景容量", act.id)
        interrupt = (
            f"SC_a{act.order}_i"
            if requested or (not directed and interrupt_acts is None and n > len(act.entry_slots))
            else None
        )
        names = [f"SC_a{act.order}_n{i}" for i in range(n - int(interrupt is not None))]
        normal[act.id] = names
        graphs[act.id] = _exits(seed_card.spatial_structure, names, interrupt)
        if directed:
            # 入场支路允许独占，除入口间的边以外保留正向生成树。
            roots = set(names[: len(act.entry_slots)])
            for exits in graphs[act.id].values():
                exits[:] = [e for e in exits if e.target_scene not in roots]
            if len(names) > len(roots):
                for root in names[: len(roots)]:
                    outgoing = graphs[act.id][root]
                    if not any(e.target_scene in names for e in outgoing):
                        outgoing.append(ExitSpec(target_scene=names[len(roots)]))
        for i, slot in enumerate(act.entry_slots):
            if slot.slot_id in bindings:
                raise GateError(issues.E_ID_DUP, "入口槽重复", slot.slot_id)
            bindings[slot.slot_id] = names[i]
    for before, after in itertools.pairwise(acts):
        for i, slot in enumerate(after.entry_slots):
            source = normal[before.id][-1 - i % len(normal[before.id])]
            graphs[before.id][source].append(
                ExitSpec(target_scene=bindings[slot.slot_id], advances_act=after.id)
            )

    knowledge = {k.id: k for k in macro.global_qualities.knowledge}
    required = required_redundancy(macro, scale)
    safe = set()
    for step in macro.survival.steps:
        for key in step.required_knowledge:
            if key not in knowledge:
                raise GateError(issues.E_REF_MISSING, "保底知识未声明", key)
            safe.update(knowledge[key].summary_of or [key])
    for key in required:
        if key not in knowledge or knowledge[key].act not in graphs:
            raise GateError(issues.E_REF_MISSING, "关键知识缺少归属幕", key)
    contracts = []
    for i, act in enumerate(acts):
        previous = acts[i - 1].interface_vars if i else []
        visible = sum(k.act == act.id or k.id in previous for k in knowledge.values())
        local = min(
            scale.max_knowledge_per_act - visible,
            _quota(scale.max_knowledge - len(knowledge), len(acts), i),
        )
        if local < 0:
            raise GateError(issues.E_DIM_LIMIT, "知识数量超限", act.id)
        contracts.extend(
            _contracts(
                act,
                macro,
                scale,
                actions[i],
                graphs[act.id],
                normal[act.id],
                {k: n for k, n in required.items() if knowledge[k].act == act.id},
                safe,
                local,
            )
        )
    return bind_topology(macro, scale, contracts, bindings)


class SceneSemantics(ContractModel):
    scene: SceneId
    summary: Text
    tone_beat: ToneBeat
    related_facts: list[FactId]
    must_not_reveal: list[FactId]
    interactables: list[EntityId]


class G3Semantics(ContractModel):
    scenes: list[SceneSemantics]


def generate_g3(
    spec: GenSpec,
    seed_card: LayerEnvelope[SeedCard],
    truth: LayerEnvelope[Truth],
    macro: LayerEnvelope[MacroPlan],
    scale: ScaleConfig,
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
) -> LayerEnvelope[G3Artifact]:
    skeleton = build_topology_skeleton(spec.seed, seed_card.content, macro.content, scale)
    # M12 要求名称或别名原样出现在至少一条真实菜单标签里。
    prefs = spec.content_prefs
    banned = [
        term
        for term in (*FORBIDDEN_TERMS, *prefs.banned_elements, *prefs.banned_motifs)
        if term.strip()
    ]
    unavailable = {
        entity.id
        for entity in truth.content.entities
        if not any(
            0 < text_length(name) <= 24 and not any(term in name for term in banned)
            for name in (entity.name, *entity.aliases)
        )
    }
    response = invoke(
        G3Semantics,
        "G3",
        "mid",
        "semantics",
        dict(
            spec=spec,
            seed_card=seed_card.content,
            truth=truth.content,
            macro=macro.content,
            contracts=skeleton.contracts,
            unavailable_interactables=sorted(unavailable),
        ),
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
    )
    rows = {row.scene: row for row in response.parsed.scenes}
    if len(rows) != len(response.parsed.scenes) or set(rows) != {
        c.scene for c in skeleton.contracts
    }:
        raise GateError(issues.E_STRUCTURE, "场景语义须与骨架一一对应")
    facts = {fact.id for fact in truth.content.facts}
    entities = {entity.id for entity in truth.content.entities}
    contracts = []
    for contract in skeleton.contracts:
        row = rows[contract.scene]
        missing = (set(row.related_facts + row.must_not_reveal) - facts) | (
            set(row.interactables) - entities
        )
        if missing:
            raise GateError(
                issues.E_REF_MISSING, "场景语义引用不存在", contract.scene, *sorted(missing)
            )
        if blocked := unavailable.intersection(row.interactables):
            raise GateError(
                issues.E_INTERACTABLE_UNCOVERED,
                "交互实体无可用的 24 字内名称或别名，请另选实体",
                contract.scene,
                *sorted(blocked),
            )
        if not row.summary.strip():
            raise GateError(issues.E_TEXT_EMPTY, "场景摘要不得为空", contract.scene)
        contracts.append(contract.model_copy(update=row.model_dump(exclude={"scene"})))
    content = G3Artifact(contracts=contracts, bound_macro=skeleton.bound_macro)
    return envelope(
        "G3", content, [seed_card.content_hash, truth.content_hash, macro.content_hash], response
    )
