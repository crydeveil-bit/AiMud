"""编译流水线契约、结构预览和按文本位装配（C0-v2 §13）。"""

from collections.abc import Iterator
from hashlib import sha256
from typing import Annotated, Any, Literal, Self

import rfc8785
from pydantic import AfterValidator, Field, model_validator
from pydantic_core import to_jsonable_python

from aimud.contracts import issues
from aimud.contracts.archetypes.investigation import ArchetypeData, ChoiceCandidate, Conclusion
from aimud.contracts.conditions import Condition
from aimud.contracts.constants import ContractModel, FiniteNumber, NonNegInt, PositiveInt, Unordered
from aimud.contracts.effects import Effect
from aimud.contracts.enums import (
    ActionTag,
    Archetype,
    Difficulty,
    EndingType,
    EventKind,
    Outcome,
    Repeat,
    ScaleTier,
    SceneKind,
    Severity,
    ToneBeat,
    TriggerMode,
)
from aimud.contracts.ids import (
    ActId,
    ActionId,
    ChoicePointId,
    CodexId,
    ConclusionId,
    EndingId,
    EntityId,
    EventId,
    FactId,
    FlagId,
    ItemId,
    KnowledgeId,
    OverlayId,
    ProgressId,
    SceneId,
    TieredId,
    is_local_id,
)
from aimud.contracts.meta import Digest, Timestamp
from aimud.contracts.qualities import ActField, FlagDef, ItemDef, ProgressDef, TieredDef
from aimud.contracts.scenario import (
    Act,
    Action,
    Check,
    ClockDef,
    CostTag,
    DispositionTag,
    EndingMeta,
    EntryHook,
    Event,
    Meta,
    OffsetTable,
    OutcomeBlock,
    Scenario,
    StableKey,
    TimeModel,
)
from aimud.contracts.text import (
    Journal,
    NarrationSeed,
    Text,
    TextVariant,
    _check_variants,
    text_slot_id,
)
from aimud.contracts.truth import Truth


class DraftVariant(ContractModel):
    when: Condition | None = None
    seed: NarrationSeed


def _validate_order(vs: list[DraftVariant]) -> list[DraftVariant]:
    _check_variants([TextVariant(when=v.when, text=v.seed) for v in vs])
    return vs


DraftVariants = Annotated[list[DraftVariant], AfterValidator(_validate_order)]


class DraftSceneOverlay(ContractModel):
    id: OverlayId
    scene: SceneId
    when: Condition
    order: NonNegInt
    narration_seed: NarrationSeed


class DraftKnowledgeDef(ActField):
    id: KnowledgeId
    summary_of: list[KnowledgeId] = Field(default_factory=list)
    fact_refs: Unordered[FactId] = Field(min_length=1)
    note: Text

    @model_validator(mode="after")
    def _act(self) -> Self:
        self.check_act(not is_local_id(self.id))
        return self


class DraftQualities(ContractModel):
    knowledge: list[DraftKnowledgeDef]
    progress: list[ProgressDef]
    items: list[ItemDef]
    flags: list[FlagDef]
    tiered: list[TieredDef]


def _as_text(variants: list[dict[str, Any]]) -> None:
    for v in variants:
        v["text"] = v.pop("seed")


class DraftOutcomeBlock(ContractModel):
    effects: list[Effect]
    cost_tags: list[CostTag] = Field(default_factory=list)
    disposition_tags: list[DispositionTag] = Field(default_factory=list)
    is_doom_omen: bool = False
    text: DraftVariants
    narration_seed: NarrationSeed

    @model_validator(mode="after")
    def _validate_effects(self) -> Self:
        raw = self.model_dump(mode="json", by_alias=True)
        _as_text(raw["text"])
        OutcomeBlock.model_validate(raw)
        return self


class DraftAction(ContractModel):
    xp_key: StableKey | None = None
    id: ActionId
    label: DraftVariants
    visible_when: Condition
    enabled_when: Condition | None = None
    repeat: Repeat
    check: Check | None = None
    time_cost: NonNegInt
    outcomes: list[tuple[Outcome, DraftOutcomeBlock]]
    tags: Unordered[ActionTag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_action(self) -> Self:
        raw = self.model_dump(mode="json", by_alias=True)
        _as_text(raw["label"])
        for _, block in raw["outcomes"]:
            _as_text(block["text"])
        Action.model_validate(raw)
        return self


class DraftEvent(ActField):
    id: EventId
    kind: EventKind
    when: Condition | None = None
    trigger_mode: TriggerMode | None = None
    effects: list[Effect]
    cost_tags: list[CostTag] = Field(default_factory=list)
    disposition_tags: list[DispositionTag] = Field(default_factory=list)
    is_doom_omen: bool = False
    text: DraftVariants
    narration_seed: NarrationSeed

    @model_validator(mode="after")
    def _validate_event(self) -> Self:
        raw = self.model_dump(mode="json", by_alias=True)
        _as_text(raw["text"])
        Event.model_validate(raw)
        return self


class DraftSceneText(ContractModel):
    first_visit: DraftVariants
    revisit: DraftVariants


class DraftScene(ContractModel):
    id: SceneId
    kind: SceneKind
    act: ActId
    text: DraftSceneText
    actions: list[DraftAction]


class DraftEnding(ContractModel):
    id: EndingId
    type: EndingType
    text: DraftVariants
    meta: EndingMeta


class DraftCodexPlan(ContractModel):
    id: CodexId
    fact_refs: Unordered[FactId] = Field(min_length=1)
    world_anchors: Unordered[Text] = Field(default_factory=list)
    unlock_on: Unordered[EndingId] = Field(min_length=1)
    seed: NarrationSeed


class DraftAct(ContractModel):
    id: ActId
    order: NonNegInt
    interface_vars: Unordered[Text]
    time: TimeModel
    clock: ClockDef
    entry_scenes: Unordered[SceneId] = Field(min_length=1)
    entry_offset: OffsetTable | None = None
    goal_seed: NarrationSeed

    @model_validator(mode="after")
    def _offsets(self) -> Self:
        Act.model_validate(self.model_dump(exclude={"goal_seed"}))
        return self


class DraftStructure(ContractModel):
    start_scene: SceneId
    acts: list[DraftAct]
    progress_spines: Unordered[ProgressId]
    entry_hooks: list[EntryHook] = Field(default_factory=list)
    archetype_data: ArchetypeData


class StructuralScenario(ContractModel):
    meta: Meta
    truth: Truth
    qualities: DraftQualities
    structure: DraftStructure
    scenes: list[DraftScene]
    events: list[DraftEvent]
    endings: list[DraftEnding]
    overlays: list[DraftSceneOverlay]
    codex_entries: list[DraftCodexPlan] = Field(default_factory=list)


def content_digest(content: object) -> str:
    """按检查点的 JSON 表示计算内容摘要，保留默认字段与声明顺序。"""
    return sha256(rfc8785.dumps(to_jsonable_python(content, by_alias=True))).hexdigest()


Layer = Literal["G0", "G1", "G2", "G3", "G4", "G5", "G5.5", "G6", "G7"]


class LayerEnvelope[T](ContractModel):
    layer: Layer
    content: T
    content_hash: Digest
    parents: list[Digest]
    prompt_version: str | None = None
    model_id: str | None = None
    created_at: Timestamp

    @model_validator(mode="after")
    def _check_checkpoint(self) -> Self:
        if self.content_hash != content_digest(self.content):
            raise ValueError("检查点内容与 content_hash 不一致")
        if self.layer in ("G0", "G5.5"):
            if self.prompt_version is not None or self.model_id is not None:
                raise ValueError("纯代码层不得声明提示词或模型")
        elif not self.prompt_version or not self.model_id:
            raise ValueError("模型层必须声明提示词版本与实际模型")
        return self


class ContentPrefs(ContractModel):
    banned_motifs: list[Text] = Field(default_factory=list)
    banned_elements: list[Text] = Field(default_factory=list)


class RecentSeedTuple(ContractModel):
    genre_shell: Text
    anomaly_nature: Text
    emotional_motif: Text


class GenSpec(ContractModel):
    scale: Literal[ScaleTier.small, ScaleTier.medium]
    archetype: Archetype = Archetype.investigation
    difficulty: Difficulty
    seed: NonNegInt
    world_anchors: list[Text] = Field(default_factory=list, max_length=2)
    content_prefs: ContentPrefs = Field(default_factory=ContentPrefs)
    catalog_version: StableKey
    banned_fingerprints: list[Digest] = Field(default_factory=list)
    recent_tuples: list[RecentSeedTuple] = Field(default_factory=list)


class SeedCard(ContractModel):
    genre_shell: Text
    anomaly_nature: Text
    info_gap_structure: Text
    spatial_structure: Literal["linear", "hub_spoke", "ring", "layered", "open"]
    emotional_motif: Text
    banned_tropes: list[Text] = Field(min_length=2, max_length=3)
    difficulty: Difficulty
    world_anchors: list[Text] = Field(default_factory=list, max_length=2)
    fingerprint: Digest


GenTruth = Truth


class EntrySlotPlan(ContractModel):
    slot_id: StableKey
    purpose: Text


class TickPlan(ContractModel):
    tick: PositiveInt
    events: list[EventId] = Field(min_length=1)


class GlobalEventDraft(ContractModel):
    """G2 声明的全局条件/格/跨档事件草案；暂用 entry_slot 或待 G3 绑定的场景占位。"""

    id: EventId
    kind: EventKind
    act: ActId | None = None
    when: Condition | None = None
    trigger_mode: TriggerMode | None = None
    effects: list[Effect]
    cost_tags: list[CostTag] = Field(default_factory=list)
    disposition_tags: list[DispositionTag] = Field(default_factory=list)
    is_doom_omen: bool = False
    narration_seed: NarrationSeed
    text_variants: list[DraftVariant] = Field(min_length=1)

    @model_validator(mode="after")
    def _event_act(self) -> Self:
        if (self.kind == EventKind.tier_cross) != (self.act is None):
            raise ValueError("仅跨档事件不指定幕")
        return self


class ActPlan(ContractModel):
    id: ActId
    order: NonNegInt
    time: TimeModel
    ticks: list[TickPlan]
    entry_slots: list[EntrySlotPlan] = Field(min_length=1)
    entry_offset: OffsetTable | None = None
    goal_seed: NarrationSeed
    interface_vars: list[str] = Field(default_factory=list)
    scene_budget: tuple[PositiveInt, PositiveInt]
    action_budget: tuple[PositiveInt, PositiveInt]

    @model_validator(mode="after")
    def _budgets(self) -> Self:
        if (
            self.scene_budget[0] > self.scene_budget[1]
            or self.action_budget[0] > self.action_budget[1]
        ):
            raise ValueError("预算下限不得大于上限")
        return self


class EndingPlan(ContractModel):
    id: EndingId
    type: EndingType
    meta: EndingMeta
    brief: Text
    text_variants: list[DraftVariant] = Field(min_length=1)


class ChoicePointCandidatePlan(ContractModel):
    value: Text
    is_correct: bool
    consequence_note: Text


class ChoicePointPlan(ContractModel):
    id: ChoicePointId
    act: ActId
    stage: Literal["mid", "final"]
    infer_from: list[ConclusionId] = Field(min_length=1)
    consume_flag: FlagId
    candidates: list[ChoicePointCandidatePlan] = Field(min_length=3)


class SurvivalStepPlan(ContractModel):
    act: ActId
    description: Text
    required_knowledge: list[KnowledgeId] = Field(default_factory=list)
    uses_check: Literal[False] = False


class SurvivalPlan(ContractModel):
    safe_endings: list[EndingId] = Field(min_length=1)
    steps: list[SurvivalStepPlan] = Field(min_length=1)


class CodexPlan(ContractModel):
    id: CodexId
    fact_refs: list[FactId] = Field(min_length=1)
    world_anchors: list[Text] = Field(default_factory=list)
    unlock_on: list[EndingId] = Field(min_length=1)
    seed: NarrationSeed


class MacroPlan(ContractModel):
    title: Text
    acts: list[ActPlan] = Field(min_length=1)
    global_qualities: DraftQualities
    global_events: list[GlobalEventDraft]
    progress_spines: list[ProgressId] = Field(default_factory=list)
    endings: list[EndingPlan] = Field(min_length=3)
    conclusions: list[Conclusion] = Field(min_length=1)
    choice_points: list[ChoicePointPlan] = Field(min_length=2)
    entry_hooks: list[EntryHook] = Field(default_factory=list)
    codex_plans: list[CodexPlan] = Field(default_factory=list)
    survival: SurvivalPlan


class ExitSpec(ContractModel):
    target_scene: SceneId
    gate_condition: Condition | None = None
    advances_act: ActId | None = None


class ProvideDuty(ContractModel):
    kind: Literal["knowledge", "item"]
    target_id: KnowledgeId | ItemId
    independent_group: NonNegInt
    survival_safe: bool = False

    @model_validator(mode="after")
    def _target_kind(self) -> Self:
        if (self.kind == "knowledge") != self.target_id.startswith("KN_"):
            raise ValueError("提供义务与目标 ID 类型不匹配")
        return self


class GateDuty(ContractModel):
    target_description: Text
    condition: Condition


class SceneBudgets(ContractModel):
    min_actions: PositiveInt
    max_actions: PositiveInt
    max_effectful_once: NonNegInt
    max_local_knowledge: NonNegInt
    max_local_flags: NonNegInt
    max_time_cost: PositiveInt
    allowed_tiered: list[TieredId]

    @model_validator(mode="after")
    def _action_range(self) -> Self:
        if self.min_actions > self.max_actions:
            raise ValueError("行为数量下限不得大于上限")
        return self


class SceneContract(ContractModel):
    scene: SceneId
    act: ActId
    kind: SceneKind
    summary: Text
    exits: list[ExitSpec]
    related_facts: list[FactId]
    must_provide: list[ProvideDuty]
    must_gate: list[GateDuty] = Field(default_factory=list)
    must_not_reveal: list[FactId] = Field(default_factory=list)
    choice_points: list[ChoicePointId] = Field(default_factory=list)
    budgets: SceneBudgets
    interactables: list[EntityId]
    expected_entry: Text
    tone_beat: ToneBeat


class BoundMacroRefs(ContractModel):
    """G3 完成的入口槽绑定与全局事件场景引用补全。"""

    entry_slot_bindings: dict[str, SceneId]
    bound_global_events: list[DraftEvent]


class G3Artifact(ContractModel):
    contracts: list[SceneContract]
    bound_macro: BoundMacroRefs


class SceneExpansion(ContractModel):
    scene: SceneId
    first_visit_variants: list[DraftVariant] = Field(min_length=1)
    revisit_variants: list[DraftVariant] = Field(min_length=1)
    actions: list[DraftAction]
    local_events: list[DraftEvent] = Field(default_factory=list)
    local_qualities: DraftQualities
    choice_candidates: list[ChoiceCandidate] = Field(default_factory=list)


class LabelVariantPatch(ContractModel):
    action: ActionId
    variants: list[DraftVariant] = Field(min_length=1)

    @model_validator(mode="after")
    def _conditional_only(self) -> Self:
        if any(variant.when is None for variant in self.variants):
            raise ValueError("标签补丁不得含默认变体")
        return self


class OverlayArtifact(ContractModel):
    label_variants: list[LabelVariantPatch] = Field(default_factory=list)
    scene_overlays: list[DraftSceneOverlay] = Field(default_factory=list)


class RenderedVariant(ContractModel):
    slot: StableKey
    variant_index: NonNegInt
    text: Text


class RenderedCodex(ContractModel):
    id: CodexId
    title: Text
    text: Text


class TextRenderBundle(ContractModel):
    variants: list[RenderedVariant]
    journals: dict[KnowledgeId, Journal]
    codex: list[RenderedCodex] = Field(default_factory=list)
    act_goals: dict[ActId, Text]


class CriticIssue(ContractModel):
    dimension: Literal["weirdness", "novelty", "twist", "npc", "choice_tension", "prose"]
    severity: Severity
    refs: list[str] = Field(min_length=1)
    message: Text
    suggestion: Text


class CriticReport(ContractModel):
    issues: list[CriticIssue]
    summary: Text


class BlindInferenceTrial(ContractModel):
    choice_point_id: ChoicePointId
    trial_index: NonNegInt
    permutation: tuple[NonNegInt, ...]
    with_notes_pick: NonNegInt
    options_only_pick: NonNegInt
    correct_position: NonNegInt

    @model_validator(mode="after")
    def _check_positions(self) -> Self:
        size = len(self.permutation)
        if size < 3 or sorted(self.permutation) != list(range(size)):
            raise ValueError("盲测排列须覆盖全部候选且至少三项")
        if max(self.with_notes_pick, self.options_only_pick, self.correct_position) >= size:
            raise ValueError("盲测候选位置越界")
        return self


class BlindInferenceSummary(ContractModel):
    choice_point_id: ChoicePointId
    n_trials: PositiveInt
    with_notes_hits: NonNegInt
    options_only_hits: NonNegInt
    with_notes_ci_low: FiniteNumber = Field(ge=0, le=1)
    options_only_ci_low: FiniteNumber = Field(ge=0, le=1)
    passed_inference: bool
    flagged_option_leak: bool

    @model_validator(mode="after")
    def _check_hits(self) -> Self:
        if max(self.with_notes_hits, self.options_only_hits) > self.n_trials:
            raise ValueError("命中次数不得超过盲测次数")
        return self


# 所有普通文本位共用同一遍历顺序，操作对象始终为独立的 JSON 副本。
type _Row = dict[str, Any]
type _Slot = tuple[str, int]


def _slots(data: _Row) -> Iterator[tuple[_Slot, _Row, int]]:
    def variants(slot: str, rows: list[_Row], limit: int) -> Iterator[tuple[_Slot, _Row, int]]:
        for index, row in enumerate(rows):
            yield (slot, index), row, limit

    for sc in data["scenes"]:
        yield from variants(text_slot_id("first_visit", sc["id"]), sc["text"]["first_visit"], 220)
        yield from variants(text_slot_id("revisit", sc["id"]), sc["text"]["revisit"], 80)
        for action in sc["actions"]:
            aid = action["id"]
            yield from variants(text_slot_id("label", aid), action["label"], 24)
            for outcome, block in action["outcomes"]:
                yield from variants(
                    text_slot_id("outcome", aid, Outcome(outcome)), block["text"], 120
                )
    for ev in data["events"]:
        yield from variants(text_slot_id("event", ev["id"]), ev["text"], 100)
    for ov in data["overlays"]:
        yield (text_slot_id("overlay", ov["id"]), 0), ov, 80
    for ending in data["endings"]:
        yield from variants(text_slot_id("ending", ending["id"]), ending["text"], 600)


def extract_text_bundle(sc: Scenario) -> TextRenderBundle:
    """按声明顺序提取全文，便于增量修复后重新装配。"""
    return TextRenderBundle(
        variants=[
            RenderedVariant(slot=s, variant_index=i, text=row["text"])
            for (s, i), row, _ in _slots(sc.model_dump(mode="json", by_alias=True))
        ],
        journals={k.id: k.journal for k in sc.qualities.knowledge},
        codex=[RenderedCodex(id=c.id, title=c.title, text=c.text) for c in sc.codex_entries],
        act_goals={a.id: a.goal_text for a in sc.structure.acts},
    )


def materialize_structural_preview(structural: StructuralScenario) -> Scenario:
    """产出只供 M2/M3 消费的不可发行剧本。"""
    bundle = TextRenderBundle(
        variants=[
            RenderedVariant(slot=s, variant_index=i, text=f"[DRAFT:{s}#{i}]"[:limit])
            for (s, i), _, limit in _slots(structural.model_dump(mode="json", by_alias=True))
        ],
        journals={k.id: f"[DRAFT:{k.id}]"[:60] for k in structural.qualities.knowledge},
        codex=[
            RenderedCodex(id=c.id, title=f"[DRAFT:{c.id}]"[:20], text=f"[DRAFT:{c.id}/text]"[:200])
            for c in structural.codex_entries
        ],
        act_goals={a.id: f"[DRAFT:{a.id}/goal]"[:60] for a in structural.structure.acts},
    )
    return assemble_scenario(structural, bundle)


def assemble_scenario(structural: StructuralScenario, bundle: TextRenderBundle) -> Scenario:
    """逐键消费渲染结果；重复、遗漏和多余的键都视为装配失败。"""
    data = structural.model_dump(mode="json", by_alias=True)
    texts = {(v.slot, v.variant_index): v.text for v in bundle.variants}
    codex = {c.id: c for c in bundle.codex}
    journals = bundle.journals.copy()
    goals = bundle.act_goals.copy()
    if len(texts) != len(bundle.variants) or len(codex) != len(bundle.codex):
        raise ValueError(f"{issues.E_RENDER_INCOMPLETE}: 重复文本位或档案")
    seeds: dict[_Slot, str] = {}
    try:
        for key, row, _ in _slots(data):
            seeds[key] = row.pop("narration_seed" if "id" in row else "seed")
            row["text"] = texts.pop(key)
        for k in data["qualities"]["knowledge"]:
            k["journal"] = journals.pop(k["id"])
        for c in data["codex_entries"]:
            seeds[c["id"], 0] = c.pop("seed")
            rendered = codex.pop(c["id"])
            c.update(title=rendered.title, text=rendered.text)
        for a in data["structure"]["acts"]:
            seeds[a["id"], 0] = a.pop("goal_seed")
            a["goal_text"] = goals.pop(a["id"])
    except KeyError as exc:
        raise ValueError(f"{issues.E_RENDER_INCOMPLETE}: 缺少 {exc}") from exc
    if texts or journals or codex or goals:
        raise ValueError(f"{issues.E_RENDER_INCOMPLETE}: 包含额外键")
    # 编译期种子不属于发行 Schema。仅在当前对象保留不可变索引，不进入 JSON 或摘要。
    result = Scenario.model_validate(data).model_copy(
        update={"_render_seeds": tuple(seeds.items())}
    )
    if strip_texts(result) != structural:
        raise ValueError(f"{issues.E_RENDER_INCOMPLETE}: 结构漂移")
    return result


def strip_texts(sc: Scenario) -> StructuralScenario:
    """从实际结构移除正文。独立加载的全文没有 G5.5 种子，用稳定文本位名补足。"""
    seeds = dict(getattr(sc, "_render_seeds", ()))
    data = sc.model_dump(mode="json", by_alias=True)
    for key, row, _ in _slots(data):
        del row["text"]
        row["narration_seed" if "id" in row else "seed"] = seeds.get(key, f"{key[0]}#{key[1]}")
    for k in data["qualities"]["knowledge"]:
        del k["journal"]
    for c in data["codex_entries"]:
        del c["title"], c["text"]
        c["seed"] = seeds.get((c["id"], 0), c["id"])
    for a in data["structure"]["acts"]:
        del a["goal_text"]
        a["goal_seed"] = seeds.get((a["id"], 0), a["id"])
    return StructuralScenario.model_validate(data)
