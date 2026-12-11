"""分析产物（C0 第 11.4 节）：M2 在内存中交给下游的只读对象，不序列化。"""

from collections.abc import Mapping
from dataclasses import dataclass

from aimud.contracts.enums import Outcome
from aimud.contracts.ids import ActionId, EndingId, EventId, KnowledgeId, SceneId
from aimud.contracts.interpreter_api import MenuItem
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.state import LogicalKey, State


@dataclass(frozen=True, slots=True)
class Edge:
    """状态图的一条边（只保留下游需要的摘要）。"""

    action: ActionId
    outcome: Outcome
    trace: ChoiceTrace
    target: LogicalKey
    events_fired: tuple[EventId, ...]
    ended: EndingId | None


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
class Analysis:
    state_count: int
    s0: LogicalKey
    states: Mapping[LogicalKey, State]
    edges: Mapping[LogicalKey, list[Edge]]
    menus: Mapping[LogicalKey, list[MenuItem]]
    dist_true: Mapping[LogicalKey, int]
    dist_safe: Mapping[LogicalKey, int]
    reach_scenes: Mapping[LogicalKey, frozenset[SceneId]]
    reach_events: Mapping[LogicalKey, frozenset[EventId]]
    text_usage: list[TextUsage]
    path_usage: list[PathUsage]
