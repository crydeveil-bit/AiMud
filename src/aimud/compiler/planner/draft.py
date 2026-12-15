"""独立物证题的作者输入。正向留样和标的属性只写一次，不从答案反推观察。"""

from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import Field

from aimud.compiler.planner.evidence import compact_row
from aimud.compiler.planner.intent import (
    Candidate,
    Cell,
    Intent,
    IntentError,
    Observation,
    Question,
    Text,
)
from aimud.contracts import issues
from aimud.contracts.constants import ContractModel, Unordered
from aimud.contracts.ids import ActId, ChoicePointId, EndingId, EntityId, KnowledgeId, TimePointId
from aimud.contracts.text import NarrationSeed, text_length
from aimud.contracts.truth import Fact, Truth
from aimud.text_gates.code_gates import FORBIDDEN_TERMS

type Materials = dict[str, dict[str, list[str]]]
type Detail = Annotated[str, Field(min_length=2, max_length=6, pattern=r"^[一-鿿]+$")]
type Subject = Annotated[str, Field(pattern=r"^[一-鿿]+$")]


def independent(materials: Materials) -> bool:
    """联立、跨题共用或多事实槽保持完整作者格式，不猜测哪个事实应被替换。"""
    rows = [k for group in materials.values() for k in group]
    facts = [f for group in materials.values() for refs in group.values() for f in refs]
    return (
        all(len(refs) == 1 for group in materials.values() for refs in group.values())
        and len(set(rows)) == len(rows)
        and len(set(facts)) == len(facts)
    )


class Table(ContractModel):
    knowledge: KnowledgeId
    entity: EntityId
    attr: str = Field(pattern="^[a-z][a-z0-9_]*$")
    time: TimePointId | None = None
    spoiler_terms: Unordered[Text]
    sample: Detail
    cells: dict[Subject, Detail]

    def expand(self, fact_id: str) -> tuple[Observation, Fact]:
        if self.sample not in self.cells.values():
            raise IntentError(
                issues.E_CP_UNINFERABLE, "sample 须为相容标的的完整属性原文", self.knowledge
            )
        criterion = "留样" + self.sample
        details = dict(sorted(self.cells.items()))
        claim = criterion + "：" + compact_row(details) + "。"
        cells = {
            name: Cell(
                detail=detail,
                relation="compatible" if detail == self.sample else "contradiction",
                reason=name
                + detail
                + ("，与留样一致" if detail == self.sample else "，与留样不符"),
            )
            for name, detail in details.items()
        }
        return (
            Observation(
                knowledge=self.knowledge,
                claim=claim,
                attribute=self.attr,
                facts=(fact_id,),
                cells=cells,
                criterion=criterion,
            ),
            Fact(
                id=fact_id,
                entity=self.entity,
                attr=self.attr,
                time=self.time,
                value=claim,
                statement=claim,
                spoiler_terms=self.spoiler_terms,
            ),
        )


class TableQuestion(ContractModel):
    id: ChoicePointId
    stage: Literal["mid", "final"]
    ask: Text
    answer: Text
    candidates: tuple[Candidate, ...] = Field(min_length=3)
    observations: tuple[Table, ...] = Field(min_length=1)


class TableIntent(ContractModel):
    questions: tuple[TableQuestion, ...] = Field(min_length=1)
    retreat: Text


class TableStory(ContractModel):
    title: NarrationSeed
    truth: Truth
    intent: TableIntent
    goals: dict[ActId, NarrationSeed]
    scenes: dict[ActId, Annotated[list[NarrationSeed], Field(min_length=2, max_length=64)]]
    endings: dict[EndingId, NarrationSeed]

    def expand(self, materials: Materials, banned: Sequence[str] = ()) -> tuple[Truth, Intent]:
        if not independent(materials):
            raise IntentError(issues.E_FACT_CONFLICT, "共享材料须用完整观察格式")
        facts = list(self.truth.facts)
        occupied = {f.id for f in facts}
        questions = []
        for q in self.intent.questions:
            missing = sorted(materials.get(q.id, {}).keys() - {t.knowledge for t in q.observations})
            if missing:
                raise IntentError(issues.E_REF_MISSING, "漏填本题观察", q.id, *missing)
            # 具名表的标签不可再由下游改写，故应在创作层回喂长度与格式冲突。
            lengths = [text_length(c.proposition) for c in q.candidates]
            if max(lengths) > 24 or 10 * max(lengths) > 13 * min(lengths):
                raise IntentError(
                    issues.E_CP_ASYMMETRIC, "同屏短命题最长 24 字且不超过最短的 1.3 倍", q.id
                )
            if any(any(ch.isspace() for ch in c.proposition) for c in q.candidates):
                raise IntentError(issues.E_CP_CANDIDATES, "短命题不能含空格", q.id)
            observations = []
            for table in q.observations:
                refs = materials.get(q.id, {}).get(table.knowledge)
                if not refs:
                    raise IntentError(issues.E_REF_MISSING, "未授权的观察", q.id, table.knowledge)
                if refs[0] in occupied:
                    raise IntentError(
                        issues.E_FACT_CONFLICT, "观察绑定事实由表生成，不可重复提交", refs[0]
                    )
                observed, fact = table.expand(refs[0])
                occupied.add(fact.id)
                facts.append(fact)
                observations.append(observed)
            questions.append(
                Question(
                    id=q.id,
                    stage=q.stage,
                    ask=q.ask,
                    answer=q.answer,
                    candidates=q.candidates,
                    observations=tuple(observations),
                )
            )
        terms = [t for f in facts for t in f.spoiler_terms if t.strip()]
        for question in questions:
            for candidate in question.candidates:
                label = candidate.proposition
                if any(t in label for t in (*FORBIDDEN_TERMS, *banned, "[DRAFT:") if t.strip()):
                    raise IntentError(issues.E_STYLE_FORBIDDEN, "锁定命题含禁词", question.id)
                if any(t in label for t in terms):
                    raise IntentError(issues.E_SPOILER_TERM, "锁定命题不能包含剧透词", question.id)
        return self.truth.model_copy(update={"facts": facts}), Intent(
            questions=tuple(questions), retreat=self.intent.retreat
        )
