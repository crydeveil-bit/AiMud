"""数值层接口（C0 第 10 节）。"""

from dataclasses import dataclass
from typing import Protocol

from aimud.contracts.enums import Direction, Intensity, Outcome, RiskLevel
from aimud.contracts.ids import ActionId, CostId, DispositionId, RequirementTagId

OracleAnswer = Outcome | int
QueryKey = str  # "check:<action_id>"、"cost:<var>@<source>"、"disp:<var>@<source>"
ChoiceTrace = tuple[tuple[QueryKey, OracleAnswer], ...]  # 按询问顺序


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


@dataclass(frozen=True, slots=True)
class DispositionQuery:
    var: DispositionId
    direction: Direction
    intensity: Intensity
    actor: ActorState
    source: str


class Oracle(Protocol):
    def check(self, q: CheckQuery) -> Outcome: ...

    def cost(self, q: CostQuery) -> int: ...

    def disposition(self, q: DispositionQuery) -> int: ...


class ExactOracle(Oracle, Protocol):
    def distribution(
        self, q: CheckQuery | CostQuery | DispositionQuery
    ) -> list[tuple[OracleAnswer, float]]: ...
