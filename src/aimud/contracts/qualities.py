"""状态变量定义（C0 第 8.2 节）。"""

from typing import Annotated, Literal

from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from aimud.contracts import issues
from aimud.contracts.constants import MAX_TIERS, ContractModel, NonNegInt, PositiveInt, Unordered
from aimud.contracts.enums import CostClass, Direction, DispClass, Polarity
from aimud.contracts.ids import (
    ActId,
    CatalogItemId,
    EventId,
    FactId,
    FlagId,
    ItemId,
    KnowledgeId,
    ProgressId,
    TieredId,
    is_local_id,
)
from aimud.contracts.text import Journal, Text


class ActField(ContractModel):
    id: str
    act: ActId | None = Field(default=None, exclude_if=lambda v: v is None)

    def check_act(self, required: bool) -> None:
        if required != (self.act is not None):
            raise PydanticCustomError(issues.E_ACT_FIELD, "归属幕字段与类型或局部性不符")


class PlayKnowledge(ActField):
    id: KnowledgeId
    journal: Journal
    # 摘要触发条件按材料声明顺序匹配，不可排序。
    summary_of: list[KnowledgeId] = Field(default_factory=list)

    @model_validator(mode="after")
    def _act(self) -> "PlayKnowledge":
        self.check_act(not is_local_id(self.id))
        return self


class KnowledgeDef(PlayKnowledge):
    fact_refs: Unordered[FactId] = Field(min_length=1)
    note: Text


class PlayProgress(ActField):
    id: ProgressId
    min: NonNegInt = 0
    max: NonNegInt
    initial: NonNegInt

    @model_validator(mode="after")
    def _range(self) -> "PlayProgress":
        if not (self.min <= self.initial <= self.max):
            raise PydanticCustomError(issues.E_RANGE_DEF, "进度初值须满足 min ≤ initial ≤ max")
        self.check_act(not is_local_id(self.id))
        return self


class ProgressDef(PlayProgress):
    note: Text


class PlayItem(ActField):
    id: ItemId
    name: Text
    max: Annotated[PositiveInt, Field(le=99)]
    exportable: CatalogItemId | None = None
    initial: NonNegInt

    @model_validator(mode="after")
    def _range(self) -> "PlayItem":
        if self.initial > self.max or (self.exportable is not None and self.initial != 0):
            raise PydanticCustomError(issues.E_RANGE_DEF, "物品初值越界或可带出物初值非零")
        self.check_act(not is_local_id(self.id))
        return self


class ItemDef(PlayItem):
    note: Text


class PlayFlag(ActField):
    id: FlagId
    reversible: bool
    initial: bool = False

    @model_validator(mode="after")
    def _range(self) -> "PlayFlag":
        if not self.reversible and self.initial:
            raise PydanticCustomError(issues.E_RANGE_DEF, "不可逆 flag 的初值必须为 False")
        self.check_act(not is_local_id(self.id))
        return self


class FlagDef(PlayFlag):
    note: Text


class TierDef(ContractModel):
    index: NonNegInt
    name: Text


class TierCrossDef(ContractModel):
    tier: NonNegInt
    direction: Direction
    event: EventId


class PlayTiered(ActField):
    cost_class: CostClass | None = None
    disp_class: DispClass | None = None
    polarity: Polarity | None = None
    meta_binding: Literal["erosion"] | None = None
    entry_binding: Literal["erosion"] | None = None
    id: TieredId
    kind: Literal["cost", "disposition"]
    tiers: list[TierDef] = Field(min_length=2, max_length=MAX_TIERS)
    initial: NonNegInt
    cross_events: list[TierCrossDef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _tier_def(self) -> "PlayTiered":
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
        cost = self.kind == "cost"
        if (
            (self.cost_class is not None) != cost
            or (self.disp_class is None) != cost
            or (self.polarity is None) != cost
        ):
            problem = "类别或极性与 kind 不一致"
        if ((self.meta_binding or self.entry_binding) and not cost) or (
            self.entry_binding and n < 3
        ):
            problem = "侵蚀绑定只能用于代价，入口绑定至少三档"
        if problem is not None:
            raise PydanticCustomError(issues.E_TIER_DEF, problem)
        self.check_act(False)
        return self


class TieredDef(PlayTiered):
    note: Text


class Qualities(ContractModel):
    knowledge: list[KnowledgeDef]
    progress: list[ProgressDef]
    items: list[ItemDef]
    flags: list[FlagDef]
    tiered: list[TieredDef]
