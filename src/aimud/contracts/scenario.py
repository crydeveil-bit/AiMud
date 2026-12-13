"""剧本模型（C0 第 8.3–8.8 节）。"""

import re
from collections.abc import Sequence
from typing import Annotated, Protocol, Self, runtime_checkable

from pydantic import (
    AfterValidator,
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from aimud.contracts import issues
from aimud.contracts.archetypes.investigation import ArchetypeData
from aimud.contracts.conditions import Condition
from aimud.contracts.constants import (
    SCHEMA_VERSION,
    SEED_MAX,
    ContractModel,
    FiniteNumber,
    NonNegInt,
    PositiveInt,
    SafeInt,
    Unordered,
)
from aimud.contracts.effects import AdvanceAct, Effect, EndScenario
from aimud.contracts.enums import (
    OUTCOME_ORDER,
    ActionTag,
    Archetype,
    Difficulty,
    Direction,
    EndingOutcome,
    EndingType,
    EventKind,
    Intensity,
    ItemTag,
    Outcome,
    Repeat,
    RewardClass,
    RiskLevel,
    ScaleTier,
    SceneKind,
    TriggerMode,
)
from aimud.contracts.ids import (
    ActId,
    ActionId,
    CodexId,
    CostId,
    DispositionId,
    EndingId,
    EventId,
    FactId,
    HookId,
    ItemId,
    ProgressId,
    RequirementTagId,
    SceneId,
    is_local_id,
)
from aimud.contracts.issues import E_SEED_RANGE
from aimud.contracts.qualities import (
    ActField,
    PlayFlag,
    PlayItem,
    PlayKnowledge,
    PlayProgress,
    PlayTiered,
    Qualities,
)
from aimud.contracts.text import (
    NarrationSeed,
    SceneOverlay,
    SceneText,
    Text,
    VariantList,
    text_length,
)
from aimud.contracts.truth import Truth

# ---------------------------------------------------------------- 时间与时钟


class TimeModel(ContractModel):
    ticks: PositiveInt
    steps_per_tick: PositiveInt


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
        raise PydanticCustomError(issues.E_CHECK_DEF, msg)


class CostTag(ContractModel):
    var: CostId
    intensity: Intensity


class DispositionTag(ContractModel):
    var: DispositionId
    direction: Direction
    intensity: Intensity


def _effects_end_last(effects: list[Effect]) -> None:
    for i, e in enumerate(effects):
        if isinstance(e, EndScenario | AdvanceAct) and i != len(effects) - 1:
            raise PydanticCustomError(
                issues.E_EFFECT_AFTER_END, "终止效果必须是 effects 的最后一项"
            )


def _terminal_tags(block: "PlayOutcomeBlock|PlayEvent") -> None:
    if (
        block.effects
        and isinstance(block.effects[-1], EndScenario | AdvanceAct)
        and (block.cost_tags or block.disposition_tags)
    ):
        raise PydanticCustomError(issues.E_TERMINAL_TAGS, "终止效果禁止附带代价或态度标签")


class PlayOutcomeBlock(ContractModel):
    effects: list[Effect]
    cost_tags: list[CostTag] = Field(default_factory=list)
    disposition_tags: list[DispositionTag] = Field(default_factory=list)
    is_doom_omen: bool = False
    text: VariantList

    @model_validator(mode="after")
    def _effect_after_end(self) -> Self:
        _effects_end_last(self.effects)
        _terminal_tags(self)
        return self


class OutcomeBlock(PlayOutcomeBlock):
    narration_seed: NarrationSeed


StableKey = Annotated[Text, Field(min_length=1)]


class _Action[B: PlayOutcomeBlock](ContractModel):
    xp_key: StableKey | None = None
    id: ActionId
    label: VariantList
    visible_when: Condition
    enabled_when: Condition | None = None
    repeat: Repeat
    check: Check | None = None
    time_cost: NonNegInt
    outcomes: list[tuple[Outcome, B]]
    tags: Unordered[ActionTag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _v2(self) -> Self:
        expected = list(self.check.outcomes_allowed) if self.check else [Outcome.success]
        if [o for o, _ in self.outcomes] != expected:
            raise PydanticCustomError(
                issues.E_OUTCOME_KEYS,
                "outcomes 的结果集合/顺序与检定声明不符（应为 {expected}）",
                {"expected": [o.value for o in expected]},
            )
        if (self.time_cost == 0) != is_display(self):
            raise PydanticCustomError(
                issues.E_DISPLAY_DEF, "time_cost == 0 当且仅当行为是纯展示行为"
            )
        return self


class Action(_Action[OutcomeBlock]):
    pass


class PlayAction(_Action[PlayOutcomeBlock]):
    pass


def is_display[B: PlayOutcomeBlock](action: _Action[B]) -> bool:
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


class _Scene[A](ContractModel):
    id: SceneId
    kind: SceneKind
    act: ActId
    text: SceneText
    actions: list[A]


class Scene(_Scene[Action]):
    pass


class PlayScene(_Scene[PlayAction]):
    pass


class PlayEvent(ActField):
    id: EventId
    kind: EventKind
    when: Condition | None = None
    trigger_mode: TriggerMode | None = None
    effects: list[Effect]
    cost_tags: list[CostTag] = Field(default_factory=list)
    disposition_tags: list[DispositionTag] = Field(default_factory=list)
    is_doom_omen: bool = False
    text: VariantList

    @model_validator(mode="after")
    def _v2(self) -> Self:
        if self.kind == EventKind.conditional:
            ok = self.when is not None and self.trigger_mode is not None
        else:
            ok = self.when is None and self.trigger_mode is None
        if not ok:
            raise PydanticCustomError(
                issues.E_EVENT_DEF,
                "conditional 事件必须同时有 when 与 trigger_mode，其余种类两者都必须为 None",
            )
        _effects_end_last(self.effects)
        self.check_act(self.kind == EventKind.conditional and not is_local_id(self.id))
        _terminal_tags(self)
        return self


class Event(PlayEvent):
    narration_seed: NarrationSeed


# ---------------------------------------------------------------- 幕、结构与结局


class OffsetTable(ContractModel):
    thresholds: list[SafeInt]
    offsets: list[SafeInt]

    @model_validator(mode="after")
    def _offsets(self) -> Self:
        t, o = self.thresholds, self.offsets
        if (
            len(t) > 2
            or any(n < 1 for n in t)
            or t != sorted(set(t), reverse=True)
            or len(o) != len(t) + 1
            or o[0] != 0
            or o != sorted(set(o))
        ):
            raise PydanticCustomError(issues.E_OFFSET_DEF, "入口偏移表长度、起点或顺序错误")
        return self

    def offset(self, remaining: int) -> int:
        return self.offsets[sum(remaining < t for t in self.thresholds)]


class Act(ContractModel):
    id: ActId
    order: NonNegInt
    interface_vars: Unordered[Text]
    time: TimeModel
    clock: ClockDef
    entry_scenes: Unordered[SceneId] = Field(min_length=1)
    entry_offset: OffsetTable | None = None
    goal_text: Text = ""

    @model_validator(mode="after")
    def _limits(self) -> Self:
        if self.entry_offset and self.entry_offset.offsets[-1] >= self.time.steps_per_tick:
            raise PydanticCustomError(issues.E_OFFSET_DEF, "偏移必须小于每格步数")
        if text_length(self.goal_text) > 60:
            raise PydanticCustomError(issues.E_SCHEMA, "幕目标超过 60 字")
        return self

    @property
    def total_steps(self) -> int:
        return self.time.ticks * self.time.steps_per_tick


class EntryHook(ContractModel):
    id: HookId
    requires_tag: ItemTag
    grants_item: ItemId
    consume_on_use: bool


class PlayStructure(ContractModel):
    start_scene: SceneId
    acts: list[Act]
    progress_spines: Unordered[ProgressId]
    entry_hooks: list[EntryHook] = Field(default_factory=list)


class Structure(PlayStructure):
    archetype_data: ArchetypeData


class EndingMeta(ContractModel):
    outcome: EndingOutcome
    reward_class: RewardClass
    reward_key: StableKey


class Ending(ContractModel):
    id: EndingId
    type: EndingType
    text: VariantList
    meta: EndingMeta


class PlayCodexEntry(ContractModel):
    id: CodexId
    title: Text
    text: Text
    world_anchors: Unordered[Text]
    unlock_on: Unordered[EndingId] = Field(min_length=1)

    @model_validator(mode="after")
    def _length(self) -> Self:
        if text_length(self.title) > 20 or text_length(self.text) > 200:
            raise PydanticCustomError(issues.E_SCHEMA, "档案标题或正文超长")
        return self


class CodexEntry(PlayCodexEntry):
    fact_refs: Unordered[FactId] = Field(min_length=1)


# ---------------------------------------------------------------- 顶层


_VERSION_PATTERN = r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$"


def _check_schema_version(v: str) -> str:
    major, minor = SCHEMA_VERSION.split(".")
    match = re.fullmatch(_VERSION_PATTERN, v)
    # 先比较位数，避免对任意长的外部输入执行整数转换。
    if not match or match[1] != major or len(match[2]) > len(minor) or int(match[2]) > int(minor):
        raise PydanticCustomError(
            issues.E_SCHEMA_VERSION,
            "schema_version 必须等于 {expected}：{v}",
            {"expected": SCHEMA_VERSION, "v": v},
        )
    return v


class Meta(ContractModel):
    id: Text
    title: Text
    schema_version: Annotated[
        str,
        AfterValidator(_check_schema_version),
        Field(
            json_schema_extra={
                "pattern": _VERSION_PATTERN,
                "const": SCHEMA_VERSION,
            }
        ),
    ]
    seed: NonNegInt
    archetype: Archetype
    genre_shell: Text
    scale: ScaleTier
    style_profile: Text
    difficulty: Difficulty
    world_anchors: Unordered[Text] = Field(default_factory=list, max_length=2)

    @field_validator("scale", mode="before")
    @classmethod
    def _scale(cls, v: object) -> object:
        if v == "large":
            raise PydanticCustomError(issues.E_SCHEMA, "已移除 large 档")
        return v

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
    structure: Structure
    scenes: list[Scene]
    events: list[Event]
    endings: list[Ending]
    overlays: list[SceneOverlay]
    codex_entries: list[CodexEntry] = Field(default_factory=list)


class MigrationRecord(ContractModel):
    supplement_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    reviewed_by: StableKey
    reviewed_at: StableKey


class Provenance(ContractModel):
    layer_hashes: list[tuple[Text, Text]]
    prompt_versions: list[tuple[Text, Text]]
    model_ids: list[tuple[Text, Text]]
    created_at: Text
    contracts_version: StableKey
    validator_version: StableKey
    catalog_version: StableKey | None = None
    cost_usd: FiniteNumber | None = None
    wall_seconds: FiniteNumber | None = None
    retries: NonNegInt | None = None
    migrations: list[MigrationRecord] = Field(default_factory=list)


class FrozenScenario(ContractModel):
    scenario: Scenario
    sha256: str
    provenance: Provenance


class RunnableQualities(Protocol):
    @property
    def knowledge(self) -> Sequence[PlayKnowledge]: ...
    @property
    def progress(self) -> Sequence[PlayProgress]: ...
    @property
    def items(self) -> Sequence[PlayItem]: ...
    @property
    def flags(self) -> Sequence[PlayFlag]: ...
    @property
    def tiered(self) -> Sequence[PlayTiered]: ...


@runtime_checkable
class RunnableScenario(Protocol):
    @property
    def meta(self) -> Meta: ...
    @property
    def qualities(self) -> RunnableQualities: ...
    @property
    def structure(self) -> PlayStructure: ...
    @property
    def scenes(self) -> Sequence[Scene | PlayScene]: ...
    @property
    def events(self) -> Sequence[PlayEvent]: ...
    @property
    def endings(self) -> Sequence[Ending]: ...
    @property
    def overlays(self) -> Sequence[SceneOverlay]: ...
    @property
    def codex_entries(self) -> Sequence[PlayCodexEntry]: ...
