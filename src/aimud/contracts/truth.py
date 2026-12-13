"""真相圣经（C0 第 8.1 节；运行时不读取）。"""

import re

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from aimud.contracts.constants import ContractModel, Unordered
from aimud.contracts.ids import EntityId, FactId, LawId, TimePointId, TwistId
from aimud.contracts.issues import E_SCHEMA
from aimud.contracts.text import Text

_ATTR_RE = re.compile(r"[a-z][a-z0-9_]*")


class Entity(ContractModel):
    id: EntityId
    name: Text
    aliases: Unordered[Text] = Field(default_factory=list)
    anchors: Unordered[Text] = Field(min_length=1, max_length=3)


class TimePoint(ContractModel):
    id: TimePointId
    label: Text


class Timeline(ContractModel):
    points: list[TimePoint]
    before: Unordered[tuple[TimePointId, TimePointId]]


class Fact(ContractModel):
    id: FactId
    entity: EntityId
    attr: str
    value: Text
    time: TimePointId | None = None
    statement: Text
    spoiler_terms: Unordered[Text]

    @field_validator("attr")
    @classmethod
    def _check_attr(cls, v: str) -> str:
        if _ATTR_RE.fullmatch(v) is None:
            raise PydanticCustomError(E_SCHEMA, "attr 必须匹配 [a-z][a-z0-9_]*：{v}", {"v": v})
        return v


class Law(ContractModel):
    id: LawId
    statement: Text
    cost: Text
    exploit_hint: Text


class Twist(ContractModel):
    id: TwistId
    statement: Text
    reinterprets: Unordered[FactId] = Field(min_length=1)


class Truth(ContractModel):
    entities: list[Entity]
    timeline: Timeline
    facts: list[Fact]
    laws: list[Law]
    agenda: Text
    twists: list[Twist]
