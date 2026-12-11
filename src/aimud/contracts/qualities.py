"""状态变量定义（C0 第 8.2 节）。"""

from typing import Literal

from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from aimud.contracts.constants import MAX_TIERS, ContractModel, NonNegInt
from aimud.contracts.enums import Direction
from aimud.contracts.ids import (
    EventId,
    FactId,
    FlagId,
    ItemId,
    KnowledgeId,
    ProgressId,
    TieredId,
)
from aimud.contracts.text import Text


class KnowledgeDef(ContractModel):
    id: KnowledgeId
    fact_refs: list[FactId] = Field(min_length=1)
    note: Text


class ProgressDef(ContractModel):
    id: ProgressId
    min: NonNegInt = 0
    max: NonNegInt
    initial: NonNegInt
    note: Text

    @model_validator(mode="after")
    def _range(self) -> "ProgressDef":
        if not (self.min <= self.initial <= self.max):
            raise PydanticCustomError("E_RANGE_DEF", "进度初值须满足 min ≤ initial ≤ max")
        return self


class ItemDef(ContractModel):
    id: ItemId
    name: Text
    max: int = Field(ge=1)
    initial: NonNegInt
    note: Text

    @model_validator(mode="after")
    def _range(self) -> "ItemDef":
        if not (0 <= self.initial <= self.max):
            raise PydanticCustomError("E_RANGE_DEF", "物品初值须满足 0 ≤ initial ≤ max")
        return self


class FlagDef(ContractModel):
    id: FlagId
    reversible: bool
    initial: bool = False
    note: Text

    @model_validator(mode="after")
    def _range(self) -> "FlagDef":
        if not self.reversible and self.initial:
            raise PydanticCustomError("E_RANGE_DEF", "不可逆 flag 的初值必须为 False")
        return self


class TierDef(ContractModel):
    index: NonNegInt
    name: Text


class TierCrossDef(ContractModel):
    tier: NonNegInt
    direction: Direction
    event: EventId


class TieredDef(ContractModel):
    id: TieredId
    kind: Literal["cost", "disposition"]
    tiers: list[TierDef] = Field(min_length=2, max_length=MAX_TIERS)
    initial: NonNegInt
    cross_events: list[TierCrossDef] = Field(default_factory=list)
    note: Text

    @model_validator(mode="after")
    def _tier_def(self) -> "TieredDef":
        n = len(self.tiers)
        problem: str | None = None
        if [t.index for t in self.tiers] != list(range(n)):
            problem = "tiers.index 必须为 0..n-1 连续"
        elif not (0 <= self.initial < n):
            problem = "initial 必须满足 0 ≤ initial < n"
        elif any(not (0 <= c.tier <= n - 1) for c in self.cross_events):
            problem = "cross_events.tier 必须在 [0, n-1] 内"
        elif (self.kind == "cost") != self.id.startswith("CS_") or (
            self.kind == "disposition"
        ) != self.id.startswith("DP_"):
            problem = "kind 与 id 前缀不一致（cost ⇔ CS，disposition ⇔ DP）"
        else:
            keys = [(c.tier, c.direction) for c in self.cross_events]
            if len(set(keys)) != len(keys):
                problem = "cross_events 中 (tier, direction) 重复"
            elif any(
                (c.tier == 0 and c.direction == Direction.up)
                or (c.tier == n - 1 and c.direction == Direction.down)
                for c in self.cross_events
            ):
                problem = "不得出现不可能发生的跨档 (0, up) 或 (n-1, down)"
        if problem is not None:
            raise PydanticCustomError("E_TIER_DEF", problem)
        return self


class Qualities(ContractModel):
    knowledge: list[KnowledgeDef]
    progress: list[ProgressDef]
    items: list[ItemDef]
    flags: list[FlagDef]
    tiered: list[TieredDef]
