"""调查原型数据与纯函数（C0 第 8.9 节）。"""

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from aimud.contracts.conditions import Condition, knowledge_polarity
from aimud.contracts.constants import ContractModel, Unordered
from aimud.contracts.effects import AddProgress, AdvanceAct, MoveTo, SetProgress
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
    fact_refs: Unordered[FactId] = Field(min_length=1)
    support_sets: Unordered[Annotated[Unordered[SupportItemId], Field(min_length=1)]] = Field(
        min_length=1
    )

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
    infer_from: Unordered[ConclusionId] = Field(min_length=1)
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


def infer_closure(
    sc: "Scenario|InvestigationData", x: ChoicePoint | Conclusion | str
) -> frozenset[KnowledgeId]:
    """递归展开全部可选证据，遇到知识（包括摘要）即停止。"""
    data = sc if isinstance(sc, InvestigationData) else sc.structure.archetype_data
    by_id = {c.id: c for c in data.conclusions}
    if isinstance(x, str) and x.startswith("CP_"):
        x = next(cp for cp in data.choice_points if cp.id == x)
    if isinstance(x, Conclusion):
        by_id[x.id] = x
        x = x.id
    todo = list(x.infer_from) if isinstance(x, ChoicePoint) else [x]
    seen: set[str] = set()
    while todo:
        item = todo.pop()
        if item not in seen:
            seen.add(item)
            if item in by_id:
                todo.extend(it for ss in by_id[item].support_sets for it in ss)
    return frozenset(k for k in seen if _is_knowledge(k))


def _materials(sc: "Scenario", keys: set[str]) -> frozenset[KnowledgeId]:
    return frozenset(keys).union(
        it for k in sc.qualities.knowledge if k.id in keys for it in k.summary_of
    )


def proof_closure(sc: "Scenario", x: ChoicePoint | Conclusion | str) -> frozenset[KnowledgeId]:
    return _materials(sc, set(infer_closure(sc, x)))


def key_knowledge(sc: "Scenario") -> frozenset[KnowledgeId]:
    """抉择依赖、结构性行为的正极性门控及其摘要材料。"""
    keys = {k for cp in sc.structure.archetype_data.choice_points for k in infer_closure(sc, cp)}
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
    return _materials(sc, keys)


def _advances(outcomes: "list[tuple[Outcome, OutcomeBlock]]", spines: set[str]) -> bool:
    for _, block in outcomes:
        for eff in block.effects:
            if isinstance(eff, SetProgress | AddProgress) and eff.var in spines:
                return True
            if isinstance(eff, MoveTo | AdvanceAct):
                return True
    return False
