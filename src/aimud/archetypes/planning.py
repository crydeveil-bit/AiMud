"""G2 先验证结论与知识可见域，G3 再按实际途径分配检查冗余。"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from graphlib import CycleError, TopologicalSorter

from aimud.contracts import issues as codes
from aimud.contracts.archetypes.investigation import InvestigationData, infer_closure
from aimud.contracts.config import ScaleConfig
from aimud.contracts.enums import Severity
from aimud.contracts.ids import KnowledgeId
from aimud.contracts.issues import Issue
from aimud.contracts.pipeline import MacroPlan, SceneContract


def _problem(code: str, message: str, *refs: str) -> Issue:
    return Issue(
        code=code,
        message=message,
        layer="V4" if code == codes.E_REDUNDANCY else "V3",
        severity=Severity.error,
        refs=list(refs),
    )


def _proofs(plan: MacroPlan) -> dict[str, frozenset[str]]:
    # C0 的展开在知识节点处停止；摘要材料的可见性由其所属幕负责。
    data = InvestigationData(
        archetype="investigation", conclusions=plan.conclusions, choice_points=[]
    )
    return {c.id: infer_closure(data, c) for c in plan.conclusions}


def validate_macro_investigation(plan: MacroPlan, scale: ScaleConfig) -> list[Issue]:
    errors = []
    knowledge = {k.id: k for k in plan.global_qualities.knowledge}
    flags = {f.id: f for f in plan.global_qualities.flags}
    known = {c.id for c in plan.conclusions}
    seen: set[str] = set()
    for node in [c.id for c in plan.conclusions] + [cp.id for cp in plan.choice_points]:
        if node in seen:
            errors.append(_problem(codes.E_ID_DUP, "重复的推理节点", node))
        seen.add(node)
    graph: dict[str, list[str]] = {}
    for c in plan.conclusions:
        graph[c.id] = []
        for group in c.support_sets:
            for item in group:
                if item in known:
                    graph[c.id].append(item)
                elif item not in knowledge:
                    errors.append(_problem(codes.E_REF_MISSING, "证据未声明", c.id, item))
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        errors.append(_problem(codes.E_CONCLUSION_CYCLE, "结论依赖成环", *exc.args[1]))
    proofs = _proofs(plan)
    cps = plan.choice_points
    if len(cps) < scale.min_choice_points or {cp.stage for cp in cps} != {"mid", "final"}:
        errors.append(_problem(codes.E_CP_COUNT, "抉择点数量不足或缺少中段、终局题"))
    acts = sorted(plan.acts, key=lambda a: a.order)
    previous = {a.id: set(acts[i - 1].interface_vars) if i else set() for i, a in enumerate(acts)}
    used: set[str] = set()
    for cp in cps:
        if cp.act not in previous:
            errors.append(_problem(codes.E_REF_MISSING, "抉择点归属幕未声明", cp.id, cp.act))
        if (
            len(cp.candidates) < 3
            or sum(c.is_correct for c in cp.candidates) != 1
            or len({c.value for c in cp.candidates}) != len(cp.candidates)
        ):
            errors.append(
                _problem(codes.E_CP_CANDIDATES, "须至少三个不同候选且只有一个正确", cp.id)
            )
        flag = flags.get(cp.consume_flag)
        if (
            flag is None
            or flag.reversible
            or flag.id in used
            or (flag.act != cp.act and flag.id not in previous.get(cp.act, set()))
        ):
            errors.append(
                _problem(
                    codes.E_CP_CONSUME,
                    "消费标记须为本幕可见的专有不可逆标记",
                    cp.id,
                    cp.consume_flag,
                )
            )
        used.add(cp.consume_flag)
        for ref in cp.infer_from:
            if ref not in proofs:
                errors.append(_problem(codes.E_REF_MISSING, "抉择结论未声明", cp.id, ref))
            for key in sorted(proofs.get(ref, ())):
                if (
                    key in knowledge
                    and knowledge[key].act != cp.act
                    and key not in previous.get(cp.act, set())
                ):
                    errors.append(_problem(codes.E_ACT_SCOPE, "推理依据不在本幕可见域", cp.id, key))
    return errors


def required_redundancy(plan: MacroPlan, scale: ScaleConfig) -> dict[KnowledgeId, int]:
    proofs = _proofs(plan)
    summaries = {k.id: k.summary_of for k in plan.global_qualities.knowledge if k.summary_of}
    requirements: dict[str, int] = {}

    def require(key: str, minimum: int) -> None:
        for material in summaries.get(key, [key]):
            requirements[material] = max(requirements.get(material, 0), minimum)

    for cp in plan.choice_points:
        threshold = scale.redundancy_final if cp.stage == "final" else scale.redundancy_key
        for ref in cp.infer_from:
            for key in sorted(proofs.get(ref, ())):
                require(key, threshold)
    for step in plan.survival.steps:
        for key in step.required_knowledge:
            require(key, scale.redundancy_key)
    return dict(sorted(requirements.items()))


def verify_contract_redundancy(
    contracts: Sequence[SceneContract], required: Mapping[KnowledgeId, int]
) -> list[Issue]:
    paths: dict[str, set[tuple[str, int]]] = defaultdict(set)
    for contract in contracts:
        for duty in contract.must_provide:
            if duty.kind == "knowledge":
                paths[duty.target_id].add((contract.scene, duty.independent_group))
    return [
        _problem(
            codes.E_REDUNDANCY,
            f"独立途径不足（需要 {count}，已分配 {len(paths[key])}）",
            key,
            *sorted({scene for scene, _ in paths[key]}),
        )
        for key, count in sorted(required.items())
        if len(paths[key]) < count
    ]
