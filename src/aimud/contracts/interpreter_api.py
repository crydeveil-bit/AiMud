"""解释器接口（C0 第 11 节，D10）：只含数据结构、异常与函数签名，不含实现。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from aimud.contracts.conditions import Condition
from aimud.contracts.config import MetricsConfig, ScaleConfig
from aimud.contracts.constants import Mask, NonNegInt
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Direction, Outcome
from aimud.contracts.ids import ActId, ActionId, EndingId, EventId, KnowledgeId, OverlayId, SceneId
from aimud.contracts.issues import Issue, Report
from aimud.contracts.oracle import ActorProfile, AppliedModifier, ChoiceTrace, Oracle
from aimud.contracts.scenario import RunnableScenario, Scenario
from aimud.contracts.state import ScenarioIndex, State
from aimud.contracts.text import TextRef, TextVariant

if TYPE_CHECKING:
    from aimud.contracts.analysis import Analysis
    from aimud.contracts.archetypes import ArchetypePlugin
    from aimud.contracts.meta import Catalog, Loadout, MetaConfig
    from aimud.contracts.simulation import Policy, RunRecord


@dataclass(frozen=True, slots=True)
class MenuItem:
    """菜单只显示选项文字和是否可选，不显示检定、风险、耗时。"""

    action: ActionId
    enabled: bool
    label: str


@dataclass(frozen=True, slots=True)
class StepLog:
    action: ActionId
    outcome: Outcome
    trace: ChoiceTrace
    tier_crossings: list[tuple[str, NonNegInt, Direction]]
    ticks_crossed: list[NonNegInt]
    events_fired: list[EventId]
    scene_before: SceneId
    scene_after: SceneId
    entered_new_scene: bool
    ended: EndingId | None
    rendered: list[TextRef]
    action_changed: bool
    knowledge_before_action: Mask
    knowledge_after_action: Mask
    event_knowledge_before: list[Mask]
    event_knowledge_after: list[Mask]
    act_advanced: tuple[ActId, ActId, SceneId, NonNegInt] | None
    terminated_by: str | None
    knowledge_granted: list[KnowledgeId]
    action_granted: list[KnowledgeId]
    modifiers_applied: list[AppliedModifier]


@dataclass(frozen=True, slots=True)
class StepResult:
    state: State
    log: StepLog


class ScenarioFault(Exception):
    """剧本缺陷导致的运行时故障。"""

    code: str
    refs: list[str]
    message: str
    trace: ChoiceTrace

    def __init__(
        self,
        code: str,
        message: str,
        refs: Sequence[str] = (),
        trace: ChoiceTrace = (),
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.refs = list(refs)
        self.trace = trace


class BranchLimitExceeded(Exception):
    """单步答案叶超限。"""


class IllegalAction(Exception):
    """行为在当前状态下不可选。"""


@dataclass(frozen=True, slots=True)
class Branch:
    """``successors`` 的一个分支：result 与 fault 恰有其一。"""

    trace: ChoiceTrace
    result: StepResult | None
    fault: ScenarioFault | None


class InitialStateFn(Protocol):
    def __call__(
        self, sc: RunnableScenario, idx: ScenarioIndex, ctx: EntryContext | None = None
    ) -> State: ...


class MenuFn(Protocol):
    def __call__(self, sc: RunnableScenario, idx: ScenarioIndex, s: State) -> list[MenuItem]: ...


class StepFn(Protocol):
    def __call__(
        self, sc: RunnableScenario, idx: ScenarioIndex, s: State, action: ActionId, oracle: Oracle
    ) -> StepResult: ...


class SuccessorsFn(Protocol):
    def __call__(
        self,
        sc: RunnableScenario,
        idx: ScenarioIndex,
        s: State,
        action: ActionId,
        *,
        branch_limit: int | None = None,
    ) -> list[Branch]: ...


class EvalConditionFn(Protocol):
    def __call__(
        self, sc: RunnableScenario, idx: ScenarioIndex, s: State, cond: Condition
    ) -> bool: ...


class SelectVariantFn(Protocol):
    def __call__(
        self, sc: RunnableScenario, idx: ScenarioIndex, s: State, variants: Sequence[TextVariant]
    ) -> int: ...


class ActiveOverlaysFn(Protocol):
    def __call__(self, sc: RunnableScenario, idx: ScenarioIndex, s: State) -> list[OverlayId]: ...


class RenderOpeningFn(Protocol):
    def __call__(self, sc: RunnableScenario, idx: ScenarioIndex, s0: State) -> list[TextRef]: ...


class RenderTurnFn(Protocol):
    def __call__(
        self, sc: RunnableScenario, idx: ScenarioIndex, before: State, result: StepResult
    ) -> list[TextRef]: ...


class ResolveTextFn(Protocol):
    def __call__(self, sc: RunnableScenario, ref: TextRef) -> str: ...


class InterpreterModule(Protocol):
    """解释器模块应满足的结构类型（M1 可写 ``_check: InterpreterModule = aimud.interpreter``）。"""

    def initial_state(
        self, sc: RunnableScenario, idx: ScenarioIndex, ctx: EntryContext | None = None
    ) -> State: ...

    def menu(self, sc: RunnableScenario, idx: ScenarioIndex, s: State) -> list[MenuItem]: ...

    def step(
        self, sc: RunnableScenario, idx: ScenarioIndex, s: State, action: ActionId, oracle: Oracle
    ) -> StepResult: ...

    def successors(
        self,
        sc: RunnableScenario,
        idx: ScenarioIndex,
        s: State,
        action: ActionId,
        *,
        branch_limit: int | None = None,
    ) -> list[Branch]: ...

    def eval_condition(
        self, sc: RunnableScenario, idx: ScenarioIndex, s: State, cond: Condition
    ) -> bool: ...

    def select_variant(
        self, sc: RunnableScenario, idx: ScenarioIndex, s: State, variants: Sequence[TextVariant]
    ) -> int: ...

    def active_overlays(
        self, sc: RunnableScenario, idx: ScenarioIndex, s: State
    ) -> list[OverlayId]: ...

    def render_opening(
        self, sc: RunnableScenario, idx: ScenarioIndex, s0: State
    ) -> list[TextRef]: ...

    def render_turn(
        self, sc: RunnableScenario, idx: ScenarioIndex, before: State, result: StepResult
    ) -> list[TextRef]: ...

    def resolve_text(self, sc: RunnableScenario, ref: TextRef) -> str: ...


# ---- 第 11.3 节：模拟与分析的入口签名


class SimulateFn(Protocol):
    def __call__(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        policy: Policy,
        oracle_factory: Callable[[int, ActorProfile, Catalog], Oracle],
        n: int,
        seed: int,
        analysis: Analysis,
        plugin: ArchetypePlugin,
        *,
        loadout: Loadout,
        catalog: Catalog,
    ) -> list[RunRecord]: ...


class SimMetricsFn(Protocol):
    def __call__(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        records: Mapping[tuple[str, EntryContext, str], list[RunRecord]],
        metrics: MetricsConfig,
        *,
        config: MetaConfig,
        key_knowledge_ids: tuple[KnowledgeId, ...],
    ) -> tuple[list[Issue], list[tuple[str, float]]]: ...


class ValidateFn(Protocol):
    def __call__(
        self,
        sc: Scenario,
        scale: ScaleConfig,
        metrics: MetricsConfig,
        plugin: ArchetypePlugin,
        catalog: Catalog | None = None,
    ) -> tuple[Report, Analysis | None]: ...
