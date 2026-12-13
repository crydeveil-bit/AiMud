"""模拟策略接口（C0 第 13.5 节）：只含签名与数据结构，策略由 M3 实现。"""

from dataclasses import dataclass, field
from random import Random
from typing import Protocol

from aimud.contracts.constants import DerivedSeed, NonNegInt, UnorderedFrozen
from aimud.contracts.entry import EntryContext
from aimud.contracts.ids import ActionId, EndingId, KnowledgeId
from aimud.contracts.interpreter_api import MenuItem, StepLog
from aimud.contracts.oracle import ActorProfile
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
    run_index: NonNegInt
    seed: DerivedSeed
    logs: list[StepLog]
    option_counts: list[NonNegInt]  # 与 logs 等长：该回合做选择时 A 的大小
    new_knowledge: list[bool]  # 与 logs 等长：bool(log.knowledge_granted)
    ending: EndingId | None
    profile: ActorProfile
    entry_context: EntryContext
    scoring_knowledge: UnorderedFrozen[KnowledgeId]
    final_seen_knowledge: UnorderedFrozen[KnowledgeId]
    final_export_bank: tuple[NonNegInt, ...]
    turn_chars: list[NonNegInt]
    guaranteed_at_entry: bool
    fallback_count: NonNegInt
