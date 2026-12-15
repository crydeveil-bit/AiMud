"""将已求得的结构决定降至原有 G2、G3、G4、G5、G5.5 边界，核对精确往返。"""

from dataclasses import dataclass
from random import Random

from pydantic import ValidationError

from aimud.archetypes.planning import validate_macro_investigation
from aimud.compiler.common import GateError, envelope
from aimud.compiler.g2_macro import (
    _check_crossings,
    _check_global_refs,
    _check_summary_ticks,
    _clock,
    _dimensions,
    _summaries,
)
from aimud.compiler.g3_skeleton import bind_topology
from aimud.compiler.g4_scene import SceneScope, validate_expansion
from aimud.compiler.g5_overlay import validate_overlays
from aimud.compiler.g55_merge import merge_decisions
from aimud.compiler.planner.bindings import Bindings, capture, verify
from aimud.compiler.preflight import check_sources
from aimud.contracts import issues
from aimud.contracts.archetypes.investigation import ChoicePoint
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE
from aimud.contracts.effects import AdvanceAct, EnterInterrupt, GrantKnowledge, MoveTo
from aimud.contracts.enums import EndingType, Repeat, ScaleTier, ToneBeat
from aimud.contracts.hashing import stable_hash
from aimud.contracts.ids import local_scene_slug
from aimud.contracts.pipeline import (
    ActPlan,
    ChoicePointPlan,
    DraftAction,
    DraftQualities,
    DraftScene,
    ExitSpec,
    G3Artifact,
    GlobalEventDraft,
    LayerEnvelope,
    MacroPlan,
    OverlayArtifact,
    ProvideDuty,
    SceneBudgets,
    SceneContract,
    SceneExpansion,
    StructuralScenario,
    content_digest,
)

__all__ = ["Bindings", "Stages", "capture", "lower", "materialize", "verify"]


@dataclass(frozen=True, slots=True)
class Stages:
    macro: MacroPlan
    graph: G3Artifact
    expansions: tuple[SceneExpansion, ...]
    overlay: OverlayArtifact


def _qualities(sc: StructuralScenario, scene: str | None) -> DraftQualities:
    def owned(key: str) -> bool:
        slug = local_scene_slug(key)
        return scene == ("SC_" + slug if slug else None)

    return DraftQualities.model_validate(
        {
            name: [v for v in getattr(sc.qualities, name) if owned(v.id)]
            for name in DraftQualities.model_fields
        }
    )


def _macro(sc: StructuralScenario) -> MacroPlan:
    by_scene = {s.id: s.act for s in sc.scenes}
    tick_owner = {e: a.id for a in sc.structure.acts for t in a.clock.ticks for e in t.events}
    acts = []
    for act in sc.structure.acts:
        group = [s for s in sc.scenes if s.act == act.id]
        count = sum(len(s.actions) for s in group)
        acts.append(
            ActPlan.model_validate(
                {
                    **act.model_dump(exclude={"clock", "entry_scenes"}),
                    "ticks": act.clock.model_dump()["ticks"],
                    "entry_slots": [
                        {"slot_id": s, "purpose": act.goal_seed} for s in act.entry_scenes
                    ],
                    "scene_budget": (len(group), len(group)),
                    "action_budget": (count, count),
                }
            )
        )
    data = sc.structure.archetype_data
    choices = []
    for cp in data.choice_points:
        if cp.scene not in by_scene:
            raise GateError(issues.E_REF_MISSING, "抉择场景不存在", cp.id, cp.scene)
        choices.append(
            ChoicePointPlan.model_validate(
                {
                    **cp.model_dump(exclude={"scene", "candidates"}),
                    "act": by_scene[cp.scene],
                    "candidates": [
                        dict(value=c.value, is_correct=c.is_correct, consequence_note=c.action)
                        for c in cp.candidates
                    ],
                }
            )
        )
    return MacroPlan.model_validate(
        dict(
            title=sc.meta.title,
            acts=acts,
            global_qualities=_qualities(sc, None),
            global_events=[
                GlobalEventDraft.model_validate(
                    {
                        **e.model_dump(exclude={"act", "text"}),
                        "act": tick_owner.get(e.id, e.act),
                        "text_variants": e.text,
                    }
                )
                for e in sc.events
                if local_scene_slug(e.id) is None
            ],
            endings=[
                {**e.model_dump(exclude={"text"}), "text_variants": e.text, "brief": e.id}
                for e in sc.endings
            ],
            progress_spines=sc.structure.progress_spines,
            conclusions=data.conclusions,
            choice_points=choices,
            entry_hooks=sc.structure.entry_hooks,
            codex_plans=[c.model_dump() for c in sc.codex_entries],
            survival=dict(
                safe_endings=[e.id for e in sc.endings if e.type == EndingType.survive],
                steps=[dict(act=a.id, description=a.goal_seed) for a in acts],
            ),
        )
    )


def _unshuffle(seed: int, scene: DraftScene, choices: list[ChoicePoint]) -> list[DraftAction]:
    """反解原有 G5.5 局部置换。候选按 ID 归位，普通行为绝不跟着移动。"""
    actions = list(scene.actions)
    for cp in reversed(choices):
        members = {c.action for c in cp.candidates}
        indices = [i for i, a in enumerate(actions) if a.id in members]
        if len(members) != len(cp.candidates) or len(indices) != len(members):
            raise GateError(issues.E_CP_CANDIDATES, "候选行动与场景不符", cp.id, scene.id)
        source = list(indices)
        Random(stable_hash(seed, cp.id)).shuffle(source)
        for before, after in zip(source, indices, strict=True):
            actions[before] = scene.actions[after]
    return actions


def _scene(sc: StructuralScenario, scene: DraftScene) -> tuple[SceneContract, SceneExpansion]:
    choices = [cp for cp in sc.structure.archetype_data.choice_points if cp.scene == scene.id]
    local = _qualities(sc, scene.id)
    part = SceneExpansion(
        scene=scene.id,
        actions=_unshuffle(sc.meta.seed, scene, choices),
        first_visit_variants=scene.text.first_visit,
        revisit_variants=scene.text.revisit,
        local_qualities=local,
        local_events=[e for e in sc.events if local_scene_slug(e.id) == scene.id[3:]],
        choice_candidates=[candidate for cp in choices for candidate in cp.candidates],
    )
    exits: dict[str, ExitSpec] = {}
    duties = []
    for i, action in enumerate(part.actions):
        seen: set[str] = set()
        for _, block in action.outcomes:
            for effect in block.effects:
                if isinstance(effect, MoveTo | EnterInterrupt):
                    exits[effect.scene] = ExitSpec(target_scene=effect.scene)
                elif isinstance(effect, AdvanceAct):
                    exits[effect.entry] = ExitSpec(
                        target_scene=effect.entry, advances_act=effect.act
                    )
                elif isinstance(effect, GrantKnowledge) and effect.k not in seen:
                    # 同一行动的不同结果只算一个来源。独立性由 G4、M2 分别复核。
                    seen.add(effect.k)
                    duties.append(
                        ProvideDuty(kind="knowledge", target_id=effect.k, independent_group=i)
                    )
    n = len(part.actions)
    budget = SceneBudgets(
        min_actions=n,
        max_actions=n,
        max_effectful_once=sum(a.repeat == Repeat.once for a in part.actions),
        max_local_knowledge=len(local.knowledge),
        max_local_flags=len(local.flags),
        max_time_cost=max(1, max((a.time_cost for a in part.actions), default=0)),
        allowed_tiered=[t.id for t in sc.qualities.tiered],
    )
    contract = SceneContract(
        scene=scene.id,
        act=scene.act,
        kind=scene.kind,
        exits=list(exits.values()),
        summary=scene.text.first_visit[-1].seed,
        related_facts=sorted({f for k in local.knowledge for f in k.fact_refs}),
        must_provide=duties,
        choice_points=[cp.id for cp in choices],
        budgets=budget,
        interactables=[],
        expected_entry=scene.text.first_visit[-1].seed,
        tone_beat=(
            ToneBeat.collapse
            if any(cp.stage == "final" for cp in choices)
            else ToneBeat.reveal
            if choices
            else ToneBeat.unease
            if duties
            else ToneBeat.setup
        ),
    )
    return contract, part


def materialize(sc: StructuralScenario) -> Stages:
    """求解结果按全局和场景归属拆分，保留原有顺序、门控、种子和效果。"""
    scale = SMALL_SCALE if sc.meta.scale == ScaleTier.small else MEDIUM_SCALE
    plan = _macro(sc)
    if problems := validate_macro_investigation(plan, scale):
        raise GateError.from_issues(problems)
    visible = _dimensions(plan, scale)
    _clock(plan)
    _summaries(plan, visible)
    _check_crossings(plan)
    _check_summary_ticks(plan)
    contracts = []
    expansions = []
    for scene in sc.scenes:
        contract, part = _scene(sc, scene)
        contracts.append(contract)
        expansions.append(part)
    graph = bind_topology(
        plan, scale, contracts, {s: s for a in sc.structure.acts for s in a.entry_scenes}
    )
    _check_global_refs(plan, graph, visible)
    scopes = {}
    for contract, part in zip(contracts, expansions, strict=True):
        validate_expansion(part, contract, plan, graph)
        if sc.overlays:
            scopes[part.scene] = SceneScope(part, contract, plan, graph)
    # 条件标签在原结构中已合入对应行动，G4 依次验证完整变体序列，G5 不重复添加。
    overlay = OverlayArtifact(scene_overlays=sc.overlays)
    validate_overlays(overlay, scopes)
    return Stages(plan, graph, tuple(expansions), overlay)


def lower(sc: StructuralScenario) -> LayerEnvelope[StructuralScenario]:
    bindings = capture(sc)
    try:
        stages = materialize(sc)
        merged = merge_decisions(
            sc.meta, sc.truth, stages.macro, stages.graph, stages.expansions, stages.overlay
        )
    except ValidationError as error:
        fault = error.errors(include_input=False)[0]
        raise GateError(
            issues.issue_code_for(fault["type"]), "决定无法装配", *map(str, fault["loc"])
        ) from error
    verify(merged, bindings)
    if merged != sc:
        raise GateError(issues.E_STRUCTURE, "G5.5 往返改变了结构或声明顺序")
    check_sources(merged)
    parents = [
        content_digest(obj)
        for obj in (
            sc.meta,
            sc.truth,
            stages.macro,
            stages.graph,
            *stages.expansions,
            stages.overlay,
        )
    ]
    return envelope("G5.5", merged, parents)
