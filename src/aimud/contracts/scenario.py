"""剧本模型（C0 第 8.3–8.8 节）。"""

from typing import Annotated

from pydantic import (
    AfterValidator,
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from aimud.contracts.archetypes.investigation import ArchetypeData
from aimud.contracts.conditions import Condition
from aimud.contracts.constants import SCHEMA_VERSION, SEED_MAX, ContractModel, NonNegInt
from aimud.contracts.effects import Effect, EndScenario
from aimud.contracts.enums import (
    OUTCOME_ORDER,
    ActionTag,
    Archetype,
    Direction,
    EndingType,
    EventKind,
    Intensity,
    Outcome,
    Repeat,
    RiskLevel,
    ScaleTier,
    SceneKind,
    TriggerMode,
)
from aimud.contracts.ids import (
    ActId,
    ActionId,
    CostId,
    DispositionId,
    EndingId,
    EventId,
    ProgressId,
    RequirementTagId,
    SceneId,
)
from aimud.contracts.issues import E_SEED_RANGE
from aimud.contracts.qualities import Qualities
from aimud.contracts.text import NarrationSeed, SceneOverlay, SceneText, Text, VariantList
from aimud.contracts.truth import Truth

# ---------------------------------------------------------------- 时间与时钟


class TimeModel(ContractModel):
    ticks: int = Field(ge=1)
    steps_per_tick: int = Field(ge=1)


class TickEntry(ContractModel):
    tick: NonNegInt
    events: list[EventId]


class ClockDef(ContractModel):
    ticks: list[TickEntry]


# ---------------------------------------------------------------- 行为


class Check(ContractModel):
    tag: RequirementTagId
    risk: RiskLevel
    outcomes_allowed: list[Outcome]

    @field_validator("outcomes_allowed")
    @classmethod
    def _check_allowed(cls, v: list[Outcome]) -> list[Outcome]:
        if Outcome.success not in v:
            msg = "outcomes_allowed 必须含 success"
        elif len(set(v)) != len(v):
            msg = "outcomes_allowed 不得重复"
        elif v != [o for o in OUTCOME_ORDER if o in v]:
            msg = "outcomes_allowed 必须按 success, failure, partial 的规范顺序排列"
        else:
            return v
        raise PydanticCustomError("E_CHECK_DEF", msg)


class CostTag(ContractModel):
    var: CostId
    intensity: Intensity


class DispositionTag(ContractModel):
    var: DispositionId
    direction: Direction
    intensity: Intensity


def _effects_end_last(effects: list[Effect]) -> None:
    for i, e in enumerate(effects):
        if isinstance(e, EndScenario) and i != len(effects) - 1:
            raise PydanticCustomError(
                "E_EFFECT_AFTER_END", "end_scenario 必须是 effects 的最后一项"
            )


class OutcomeBlock(ContractModel):
    effects: list[Effect]
    cost_tags: list[CostTag] = Field(default_factory=list)
    disposition_tags: list[DispositionTag] = Field(default_factory=list)
    is_doom_omen: bool = False
    narration_seed: NarrationSeed
    text: VariantList

    @model_validator(mode="after")
    def _effect_after_end(self) -> "OutcomeBlock":
        _effects_end_last(self.effects)
        return self


class Action(ContractModel):
    id: ActionId
    label: VariantList
    visible_when: Condition
    enabled_when: Condition | None = None
    repeat: Repeat
    check: Check | None = None
    time_cost: NonNegInt
    outcomes: list[tuple[Outcome, OutcomeBlock]]
    tags: list[ActionTag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _v2(self) -> "Action":
        expected = list(self.check.outcomes_allowed) if self.check else [Outcome.success]
        if [o for o, _ in self.outcomes] != expected:
            raise PydanticCustomError(
                "E_OUTCOME_KEYS",
                "outcomes 的结果集合/顺序与检定声明不符（应为 {expected}）",
                {"expected": [o.value for o in expected]},
            )
        if (self.time_cost == 0) != is_display(self):
            raise PydanticCustomError("E_DISPLAY_DEF", "time_cost == 0 当且仅当行为是纯展示行为")
        return self


def is_display(action: Action) -> bool:
    """纯展示行为：无检定；仅 success 且无效果与 tags；不耗时；可重复。"""
    if action.check is not None or len(action.outcomes) != 1:
        return False
    outcome, block = action.outcomes[0]
    return (
        outcome == Outcome.success
        and not block.effects
        and not block.cost_tags
        and not block.disposition_tags
        and action.time_cost == 0
        and action.repeat == Repeat.repeatable
    )


# ---------------------------------------------------------------- 场景与事件


class Scene(ContractModel):
    id: SceneId
    kind: SceneKind
    act: ActId
    text: SceneText
    actions: list[Action]


class Event(ContractModel):
    id: EventId
    kind: EventKind
    when: Condition | None = None
    trigger_mode: TriggerMode | None = None
    effects: list[Effect]
    cost_tags: list[CostTag] = Field(default_factory=list)
    disposition_tags: list[DispositionTag] = Field(default_factory=list)
    is_doom_omen: bool = False
    narration_seed: NarrationSeed
    text: VariantList

    @model_validator(mode="after")
    def _v2(self) -> "Event":
        if self.kind == EventKind.conditional:
            ok = self.when is not None and self.trigger_mode is not None
        else:
            ok = self.when is None and self.trigger_mode is None
        if not ok:
            raise PydanticCustomError(
                "E_EVENT_DEF",
                "conditional 事件必须同时有 when 与 trigger_mode，其余种类两者都必须为 None",
            )
        _effects_end_last(self.effects)
        return self


# ---------------------------------------------------------------- 幕、结构与结局


class Act(ContractModel):
    id: ActId
    order: NonNegInt
    interface_vars: list[Text]


class Structure(ContractModel):
    start_scene: SceneId
    acts: list[Act]
    progress_spines: list[ProgressId]
    archetype_data: ArchetypeData


class Ending(ContractModel):
    id: EndingId
    type: EndingType
    text: VariantList


# ---------------------------------------------------------------- 顶层


def _check_schema_version(v: str) -> str:
    if v != SCHEMA_VERSION:
        raise PydanticCustomError(
            "E_SCHEMA_VERSION",
            "schema_version 必须等于 {expected}：{v}",
            {"expected": SCHEMA_VERSION, "v": v},
        )
    return v


class Meta(ContractModel):
    id: Text
    title: Text
    schema_version: Annotated[str, AfterValidator(_check_schema_version)]
    seed: NonNegInt = Field(le=SEED_MAX)
    archetype: Archetype
    genre_shell: Text
    scale: ScaleTier
    style_profile: Text

    @field_validator("seed", mode="wrap")
    @classmethod
    def _check_seed(cls, value: object, handler: ValidatorFunctionWrapHandler) -> int:
        try:
            seed: int = handler(value)
        except ValidationError as exc:
            if exc.errors()[0]["type"] in {"greater_than_equal", "less_than_equal"}:
                raise PydanticCustomError(
                    E_SEED_RANGE, f"seed 必须在 0 到 {SEED_MAX} 之间"
                ) from exc
            raise
        return seed


class Scenario(ContractModel):
    meta: Meta
    truth: Truth
    qualities: Qualities
    time: TimeModel
    clock: ClockDef
    structure: Structure
    scenes: list[Scene]
    events: list[Event]
    endings: list[Ending]
    overlays: list[SceneOverlay]


class Provenance(ContractModel):
    layer_hashes: list[tuple[Text, Text]]
    prompt_versions: list[tuple[Text, Text]]
    model_ids: list[tuple[Text, Text]]
    created_at: Text


class FrozenScenario(ContractModel):
    scenario: Scenario
    sha256: str
    provenance: Provenance
