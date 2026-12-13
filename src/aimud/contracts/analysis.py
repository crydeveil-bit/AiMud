"""分析产物（C0 第 11.4 节）：M2 在内存中交给下游的只读对象，不序列化。"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Outcome
from aimud.contracts.ids import ActionId, EndingId, EventId, KnowledgeId, SceneId
from aimud.contracts.interpreter_api import MenuItem
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.state import LogicalKey, State


@dataclass(frozen=True, slots=True)
class Edge:
    """状态图的一条边（只保留下游需要的摘要）。"""

    action: ActionId
    outcome: Outcome | None
    trace: ChoiceTrace
    target: LogicalKey | None
    events_fired: tuple[EventId, ...]
    ended: EndingId | None
    advanced: bool
    terminated_by: str | None
    fault: str | None = None


@dataclass(frozen=True, slots=True)
class TextUsage:
    slot: str
    variant_index: int
    state_count: int
    min_knowledge: frozenset[KnowledgeId]
    first_visit_overapprox: bool


@dataclass(frozen=True, slots=True)
class PathUsage:
    knowledge: KnowledgeId
    src: str
    effective: bool


@dataclass(frozen=True, slots=True)
class ProofDetails:
    safe_win: frozenset[LogicalKey]
    doomed: frozenset[LogicalKey]
    doom_transitions: Mapping[
        tuple[LogicalKey, ActionId, ChoiceTrace, EntryContext], Literal["timeout", "structural"]
    ]
    luck: Mapping[LogicalKey, int | None]
    maxturns: Mapping[LogicalKey, int]


class Analysis(Protocol):
    """只读视图。终态菜单与边均为空，故障叶保留 fault 和 trace。"""

    @property
    def state_count(self) -> int: ...
    @property
    def act_state_counts(self) -> tuple[int, ...]: ...
    @property
    def act_synthetic_counts(self) -> tuple[int, ...]: ...
    @property
    def entry_keys(self) -> tuple[tuple[EntryContext, LogicalKey], ...]: ...
    def keys(self) -> Iterable[LogicalKey]: ...
    def in_baseline(self, k: LogicalKey) -> bool: ...
    def sources(self, k: LogicalKey) -> frozenset[EntryContext]: ...
    def state(self, k: LogicalKey) -> State: ...
    def edges(self, k: LogicalKey) -> Sequence[Edge]: ...
    def menu(self, k: LogicalKey) -> Sequence[MenuItem]: ...
    def dist_true(self, k: LogicalKey) -> int | None: ...
    def dist_safe(self, k: LogicalKey) -> int | None: ...
    def dist_act_true(self, k: LogicalKey) -> int | None: ...
    def reach_scenes(self, k: LogicalKey) -> frozenset[SceneId]: ...
    def reach_events(self, k: LogicalKey) -> frozenset[EventId]: ...
    @property
    def text_usage(self) -> Sequence[TextUsage]: ...
    @property
    def path_usage(self) -> Sequence[PathUsage]: ...
