"""调查原型数据与纯函数（C0 第 8.9 节）。"""

from collections.abc import Iterator
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from aimud.contracts.conditions import Condition, knowledge_polarity
from aimud.contracts.constants import ContractModel
from aimud.contracts.effects import AddProgress, MoveTo, SetProgress
from aimud.contracts.enums import Outcome
from aimud.contracts.ids import (
    ActionId,
    ChoicePointId,
    ConclusionId,
    FactId,
    FlagId,
    KnowledgeId,
    SceneId,
    SupportItemId,
)
from aimud.contracts.issues import E_SUPPORT_EMPTY
from aimud.contracts.text import Text

if TYPE_CHECKING:
    from aimud.contracts.scenario import OutcomeBlock, Scenario


class Conclusion(ContractModel):
    id: ConclusionId
    statement: Text
    fact_refs: list[FactId] = Field(min_length=1)
    support_sets: list[Annotated[list[SupportItemId], Field(min_length=1)]] = Field(min_length=1)

    @field_validator("support_sets", mode="before")
    @classmethod
    def _nonempty_support(cls, value: object) -> object:
        if isinstance(value, list | tuple) and (
            not value or any(isinstance(group, list | tuple) and not group for group in value)
        ):
            raise PydanticCustomError(E_SUPPORT_EMPTY, "证据组列表及每组证据均不能为空")
        return value


class ChoiceCandidate(ContractModel):
    action: ActionId
    value: Text
    is_correct: bool


class ChoicePoint(ContractModel):
    id: ChoicePointId
    scene: SceneId
    stage: Literal["mid", "final"]
    infer_from: list[ConclusionId] = Field(min_length=1)
    candidates: list[ChoiceCandidate]
    consume_flag: FlagId


class InvestigationData(ContractModel):
    archetype: Literal["investigation"]
    conclusions: list[Conclusion]
    choice_points: list[ChoicePoint]


ArchetypeData = InvestigationData


def _is_knowledge(item: str) -> bool:
    return item.startswith("KN_")


def derivable(
    data: InvestigationData, knowledge: frozenset[KnowledgeId]
) -> frozenset[ConclusionId]:
    """可推出的结论：最小不动点。

    结论的某个 support_set 中每一项都是已持有的知识或已推出的结论，则该结论可推出。
    """
    derived: set[ConclusionId] = set()
    changed = True
    while changed:
        changed = False
        for c in data.conclusions:
            if c.id in derived:
                continue
            for ss in c.support_sets:
                if all((it in knowledge) if _is_knowledge(it) else (it in derived) for it in ss):
                    derived.add(c.id)
                    changed = True
                    break
    return frozenset(derived)


def _expand_knowledge(
    data: InvestigationData, conclusion_id: ConclusionId, seen: set[ConclusionId]
) -> Iterator[KnowledgeId]:
    if conclusion_id in seen:
        return
    seen.add(conclusion_id)
    by_id = {c.id: c for c in data.conclusions}
    concl = by_id.get(conclusion_id)
    if concl is None:
        return
    for ss in concl.support_sets:
        for it in ss:
            if _is_knowledge(it):
                yield it
            else:
                yield from _expand_knowledge(data, it, seen)


def key_knowledge(sc: "Scenario") -> frozenset[KnowledgeId]:
    """关键知识 = 抉择点所需知识 ∪ 推进主线 / 移动行为的正极性前置知识。"""
    data = sc.structure.archetype_data
    keys: set[KnowledgeId] = set()
    # 第 1 部分：每个抉择点的 infer_from 递归展开后出现的全部知识
    for cp in data.choice_points:
        seen: set[ConclusionId] = set()
        for cn in cp.infer_from:
            keys.update(_expand_knowledge(data, cn, seen))
    # 第 2 部分：推进 progress_spines 或含 move_to 的行为，
    # 其 visible_when / enabled_when 中正极性的 has
    spines = set(sc.structure.progress_spines)
    for scene in sc.scenes:
        for action in scene.actions:
            if not _advances(action.outcomes, spines):
                continue
            conds: list[Condition] = [action.visible_when]
            if action.enabled_when is not None:
                conds.append(action.enabled_when)
            for cond in conds:
                keys.update(k for k, positive in knowledge_polarity(cond) if positive)
    return frozenset(keys)


def _advances(outcomes: "list[tuple[Outcome, OutcomeBlock]]", spines: set[str]) -> bool:
    for _, block in outcomes:
        for eff in block.effects:
            if isinstance(eff, SetProgress | AddProgress) and eff.var in spines:
                return True
            if isinstance(eff, MoveTo):
                return True
    return False
