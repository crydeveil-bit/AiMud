"""数值层接口（C0 第 10 节）。"""

from dataclasses import dataclass
from typing import Annotated, Protocol, Self

from pydantic import Field, ValidationInfo, model_validator
from pydantic.dataclasses import dataclass as validated

from aimud.contracts.constants import CARRY_SLOTS, PROF_MAX, ContractModel, NonNegInt, SafeInt
from aimud.contracts.enums import CostClass, Direction, DispClass, Intensity, Outcome, RiskLevel
from aimud.contracts.ids import ActionId, CatalogItemId, CostId, DispositionId, RequirementTagId

OracleAnswer = Outcome | SafeInt
QueryKey = str  # "check:<action_id>"、"cost:<var>@<source>"、"disp:<var>@<source>"
ChoiceTrace = tuple[tuple[QueryKey, OracleAnswer], ...]  # 按询问顺序


class CheckShift(ContractModel):
    tag: RequirementTagId
    levels: Annotated[NonNegInt, Field(ge=1, le=2)]


class CostDamp(ContractModel):
    cost_class: CostClass


class DispShift(ContractModel):
    disp_class: DispClass
    levels: Annotated[NonNegInt, Field(ge=1, le=1)]


NumericModifier = CheckShift | CostDamp | DispShift


class ItemInstance(ContractModel):
    instance_id: str = Field(min_length=1)
    item: CatalogItemId
    uses_left: Annotated[NonNegInt, Field(ge=1, le=3)] | None = None

    @model_validator(mode="after")
    def _catalog(self, info: ValidationInfo) -> Self:
        if info.context and (catalog := info.context.get("catalog")) is not None:
            catalog.validate_instance(self)
        return self


Proficiency = Annotated[
    tuple[Annotated[NonNegInt, Field(le=PROF_MAX)], ...], Field(min_length=8, max_length=8)
]
Reservation = Annotated[NonNegInt, Field(le=1)]
Band = Annotated[NonNegInt, Field(le=2)]


@validated(frozen=True, slots=True)
class ActorProfile:
    proficiency: Proficiency
    carried: Annotated[tuple[ItemInstance, ...], Field(max_length=CARRY_SLOTS)]
    reserved: tuple[Reservation, ...]
    erosion_band: Band

    def __post_init__(self) -> None:
        if len({i.instance_id for i in self.carried}) != len(self.carried):
            raise ValueError("重复携带实例")
        for item, r in zip(self.carried, self.reserved, strict=True):
            if r and item.uses_left is None:
                raise ValueError("被动实例不可预留")


BASELINE_PROFILE = ActorProfile((1,) * 8, (), (), 0)


@validated(frozen=True, slots=True)
class AppliedModifier:
    instance_id: str
    modifier_index: NonNegInt
    query_key: QueryKey
    query_ordinal: NonNegInt
    delta: SafeInt
    uses_left_after: NonNegInt | None


@dataclass(frozen=True, slots=True)
class ActorState:
    tiers: tuple[int, ...]  # 按 index.tiered_ids 排列的档位


@dataclass(frozen=True, slots=True)
class CheckQuery:
    tag: RequirementTagId
    risk: RiskLevel
    allowed: tuple[Outcome, ...]  # 按规范顺序 success, failure, partial
    actor: ActorState
    source: ActionId


@dataclass(frozen=True, slots=True)
class CostQuery:
    var: CostId
    intensity: Intensity
    actor: ActorState
    source: str  # 产生这次询问的行为或事件 ID
    cost_class: CostClass
    saturated: bool


@dataclass(frozen=True, slots=True)
class DispositionQuery:
    var: DispositionId
    direction: Direction
    intensity: Intensity
    actor: ActorState
    source: str
    disp_class: DispClass
    beneficial: bool
    saturated: bool


class Oracle(Protocol):
    def applied(self) -> tuple[AppliedModifier, ...]: ...
    def numeric_state(self) -> tuple[int | None, ...]: ...
    def check(self, q: CheckQuery) -> Outcome: ...

    def cost(self, q: CostQuery) -> int: ...

    def disposition(self, q: DispositionQuery) -> int: ...


class ExactOracle(Oracle, Protocol):
    def distribution(
        self, q: CheckQuery | CostQuery | DispositionQuery
    ) -> list[tuple[OracleAnswer, float]]: ...
