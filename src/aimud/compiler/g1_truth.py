"""G1 生成真相圣经，在规划前校验时间线、事实和锚点。"""

from graphlib import CycleError, TopologicalSorter

from aimud.compiler.common import GateError, envelope, invoke
from aimud.contracts import issues
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import GenSpec, LayerEnvelope, SeedCard
from aimud.contracts.text import text_length
from aimud.contracts.truth import Truth


def _validate_truth(truth: Truth, spec: GenSpec) -> None:
    timeline = truth.timeline
    seen: set[str] = set()
    for uid in (
        *(e.id for e in truth.entities),
        *(p.id for p in timeline.points),
        *(f.id for f in truth.facts),
        *(law.id for law in truth.laws),
        *(t.id for t in truth.twists),
    ):
        if uid in seen:
            raise GateError(issues.E_ID_DUP, "真相圣经中 ID 重复", uid)
        seen.add(uid)

    # 依赖图按输入声明顺序构建，使成环时给出的证据也可复现。
    order = TopologicalSorter[str]()
    for early, late in timeline.before:
        if early not in seen or late not in seen:
            raise GateError(issues.E_REF_MISSING, "时间关系引用未知时间点", early, late)
        order.add(late, early)
    try:
        order.prepare()
    except CycleError as exc:
        raise GateError(issues.E_TIMELINE_CYCLE, "时间线成环", *exc.args[1]) from exc

    facts: dict[tuple[str, str, str | None], tuple[str, str]] = {}
    for fact in truth.facts:
        for ref in (fact.entity, fact.time):
            if ref is not None and ref not in seen:
                raise GateError(issues.E_REF_MISSING, "事实引用不存在", fact.id, ref)
        key = fact.entity, fact.attr, fact.time
        first, value = facts.setdefault(key, (fact.id, fact.value))
        if value != fact.value:
            raise GateError(issues.E_FACT_CONFLICT, "同一实体属性在同一时点有多值", first, fact.id)
        for term in fact.spoiler_terms:
            if text_length(term) < 2:
                raise GateError(issues.E_SPOILER_TERM, "剧透短语去空白后至少两字", fact.id, term)
    for twist in truth.twists:
        for ref in twist.reinterprets:
            if ref not in seen:
                raise GateError(issues.E_REF_MISSING, "反转引用未知事实", twist.id, ref)

    anchors = {
        value
        for entity in truth.entities
        for value in (entity.id, entity.name, *entity.aliases, *entity.anchors)
    }
    for anchor in spec.world_anchors:
        if not anchor.strip() or anchor not in anchors:
            raise GateError(issues.E_REF_MISSING, "实体缺少指定的世界锚点", anchor)


def generate_truth(
    spec: GenSpec,
    seed_card: LayerEnvelope[SeedCard],
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
) -> LayerEnvelope[Truth]:
    response = invoke(
        Truth,
        "G1",
        "strong",
        "truth",
        {"spec": spec, "seed_card": seed_card.content},
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
    )
    _validate_truth(response.parsed, spec)
    return envelope("G1", response.parsed, [seed_card.content_hash], response)
