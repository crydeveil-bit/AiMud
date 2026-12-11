"""C0-pipeline 草案模型（C0 第 14.1–14.5、14.8 节）。

**草案，Phase 1 前由 L1 复审**；未在 C0 中给出字段细节的模型只给最小草案字段。
"""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from aimud.contracts.archetypes.investigation import ChoiceCandidate, Conclusion
from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.enums import Archetype, EndingType, ScaleTier, SceneKind, Severity
from aimud.contracts.ids import (
    ActId,
    ChoicePointId,
    ConclusionId,
    EndingId,
    EventId,
    FlagId,
    KnowledgeId,
    ProgressId,
    SceneId,
)
from aimud.contracts.qualities import Qualities
from aimud.contracts.scenario import Act, Action, Event, TimeModel
from aimud.contracts.text import SceneOverlay, Text, TextVariant
from aimud.contracts.truth import Truth

T = TypeVar("T")

Layer = Literal["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7"]


# ---------------------------------------------------------------- 14.1 产物封装


class LayerEnvelope(BaseModel, Generic[T]):  # noqa: UP046
    """各层产物封装。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    layer: Layer
    content: T
    content_hash: str
    parents: list[str]
    prompt_version: str | None = None
    model_id: str | None = None


# ---------------------------------------------------------------- G0


class GenSpec(ContractModel):
    scale: ScaleTier
    archetype: Archetype
    seed: NonNegInt
    banned_fingerprints: list[Text]


class SeedCard(ContractModel):
    genre_shell: Text
    anomaly_nature: Text
    info_gap_structure: Text
    spatial_structure: Text
    emotional_motif: Text
    banned_tropes: list[Text]
    fingerprint: Text


# ---------------------------------------------------------------- G1

GenTruth = Truth
"""G1 产物即 ``Truth``（第 8.1 节）。"""


# ---------------------------------------------------------------- G2


class EndingDecl(ContractModel):
    """结局声明。草案，Phase 1 前由 L1 复审。"""

    id: EndingId
    type: EndingType
    brief: Text


class TickPlan(ContractModel):
    """某一格的计划（绑定事件与预兆）。草案，Phase 1 前由 L1 复审。"""

    tick: NonNegInt
    event: EventId | None = None
    omen: Text


class ChoicePointCandidateValue(ContractModel):
    value: Text
    is_correct: bool


class ChoicePointPlan(ContractModel):
    id: ChoicePointId
    stage: Literal["mid", "final"]
    infer_from: list[ConclusionId] = Field(min_length=1)
    consume_flag: FlagId
    candidate_values: list[ChoicePointCandidateValue]


class SurvivalPlan(ContractModel):
    """存活路径规划。草案，Phase 1 前由 L1 复审。"""

    safe_endings: list[EndingId]
    note: Text


class ActBudget(ContractModel):
    """每幕预算。草案，Phase 1 前由 L1 复审。"""

    act: ActId
    scenes: NonNegInt
    actions: NonNegInt


class MacroPlan(ContractModel):
    acts: list[Act]
    qualities: Qualities  # 全局变量（含档位与跨档事件规划）
    progress_spines: list[ProgressId]
    endings: list[EndingDecl]
    time: TimeModel
    ticks: list[TickPlan]
    conclusions: list[Conclusion]
    choice_points: list[ChoicePointPlan]
    survival: SurvivalPlan
    budgets: list[ActBudget]


# ---------------------------------------------------------------- G3


class SceneBudget(ContractModel):
    """场景预算。草案，Phase 1 前由 L1 复审。"""

    actions: NonNegInt
    local_knowledge: NonNegInt


class SceneSkeleton(ContractModel):
    """场景骨架。草案，Phase 1 前由 L1 复审。"""

    id: SceneId
    kind: SceneKind
    act: ActId
    summary: Text


class SceneContract(ContractModel):
    """场景契约。草案，Phase 1 前由 L1 复审（沿用设计文档 3.2 节并补充 exits、budgets）。"""

    scene: SceneId
    grants: list[KnowledgeId]
    exits: list[SceneId]
    budgets: SceneBudget


# ---------------------------------------------------------------- G4


class SceneExpansion(ContractModel):
    scene: SceneId
    actions: list[Action]
    local_events: list[Event]
    local_qualities: Qualities
    choice_candidates: list[ChoiceCandidate]


# ---------------------------------------------------------------- G5


class LabelVariants(ContractModel):
    action: str
    variants: list[TextVariant]


class TickOmenVariants(ContractModel):
    event: EventId
    variants: list[TextVariant]


class OverlayArtifact(ContractModel):
    label_variants: list[LabelVariants]
    scene_overlays: list[SceneOverlay]
    tick_omens: list[TickOmenVariants]


# ---------------------------------------------------------------- 14.8 Critic


class CriticIssue(ContractModel):
    """``refs`` 为空或引用了不存在的 ID 的问题，由调用方丢弃。"""

    dimension: str
    severity: Severity
    refs: list[str] = Field(min_length=1)
    message: Text
    suggestion: Text
