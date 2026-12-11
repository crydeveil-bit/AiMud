"""模拟策略接口（C0 第 13.5 节）：只含签名与数据结构，策略由 M3 实现。"""

from dataclasses import dataclass, field
from random import Random
from typing import Protocol

from aimud.contracts.ids import ActionId, EndingId
from aimud.contracts.interpreter_api import MenuItem, StepLog
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex, State


@dataclass(slots=True)
class RunContext:
    """单局上下文（含可变集合，故不 frozen）。"""

    tried: set[ActionId] = field(default_factory=set)  # 本局已选过的行为


class Policy(Protocol):
    name: str

    def choose(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        s: State,
        menu: list[MenuItem],
        rng: Random,
        ctx: RunContext,
    ) -> ActionId: ...


@dataclass(frozen=True, slots=True)
class RunRecord:
    policy: str
    run_index: int
    seed: int
    logs: list[StepLog]
    option_counts: list[int]  # 与 logs 等长：该回合做选择时 A 的大小
    new_knowledge: list[bool]  # 与 logs 等长：该回合结束时 knowledge 是否比回合开始时多
    ending: EndingId | None
