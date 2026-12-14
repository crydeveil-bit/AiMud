"""按合同声明顺序组装结构态，保留所有冻结输入不变。"""

from collections.abc import Sequence
from random import Random

from aimud.compiler.common import GateError, envelope
from aimud.compiler.g3_skeleton import bind_endings
from aimud.contracts import issues
from aimud.contracts.archetypes.investigation import ChoicePoint, InvestigationData
from aimud.contracts.constants import SCHEMA_VERSION
from aimud.contracts.hashing import stable_hash
from aimud.contracts.pipeline import (
    DraftAct,
    DraftCodexPlan,
    DraftQualities,
    DraftScene,
    DraftSceneText,
    DraftStructure,
    DraftVariant,
    G3Artifact,
    GenSpec,
    LayerEnvelope,
    MacroPlan,
    OverlayArtifact,
    SceneExpansion,
    SeedCard,
    StructuralScenario,
)
from aimud.contracts.scenario import ClockDef, Meta, TickEntry
from aimud.contracts.truth import Truth


def merge_structural(
    spec: GenSpec,
    seed_card: LayerEnvelope[SeedCard],
    truth: LayerEnvelope[Truth],
    macro: LayerEnvelope[MacroPlan],
    g3: LayerEnvelope[G3Artifact],
    expansions: Sequence[LayerEnvelope[SceneExpansion]],
    overlay: LayerEnvelope[OverlayArtifact],
) -> LayerEnvelope[StructuralScenario]:
    meta = Meta(
        id=f"gen_{spec.seed}_{seed_card.content_hash[:12]}",
        title=macro.content.title,
        schema_version=SCHEMA_VERSION,
        seed=spec.seed,
        archetype=spec.archetype,
        genre_shell=seed_card.content.genre_shell,
        scale=spec.scale,
        style_profile="v1.0",
        difficulty=spec.difficulty,
        world_anchors=spec.world_anchors,
    )
    draft = merge_decisions(
        meta,
        truth.content,
        macro.content,
        g3.content,
        [e.content for e in expansions],
        overlay.content,
    )
    by_scene = {e.content.scene: e for e in expansions}
    ids = [c.scene for c in g3.content.contracts]
    parents = [
        seed_card.content_hash,
        truth.content_hash,
        macro.content_hash,
        g3.content_hash,
        *(by_scene[s].content_hash for s in ids),
        overlay.content_hash,
    ]
    return envelope("G5.5", draft, parents)


def merge_decisions(
    meta: Meta,
    truth: Truth,
    plan: MacroPlan,
    topology: G3Artifact,
    expansions: Sequence[SceneExpansion],
    overlay: OverlayArtifact,
) -> StructuralScenario:
    """G5.5 的唯一合并实现。离线求解可直接传入纯代码产物，无需伪造模型信封。"""
    by_scene = {e.scene: e for e in expansions}
    ids = [c.scene for c in topology.contracts]
    if set(by_scene) != set(ids) or len(by_scene) != len(expansions) or len(set(ids)) != len(ids):
        raise GateError(issues.E_REF_MISSING, "展开结果须逐场景唯一覆盖合同")
    parts = [by_scene[s] for s in ids]
    groups = [plan.global_qualities, *(p.local_qualities for p in parts)]
    qualities = DraftQualities.model_validate(
        {
            name: [row for group in groups for row in getattr(group, name)]
            for name in DraftQualities.model_fields
        }
    )
    patches: dict[str, list[DraftVariant]] = {}
    for patch in overlay.label_variants:
        patches.setdefault(patch.action, []).extend(patch.variants)
    cp_plans = {cp.id: cp for cp in plan.choice_points}
    choices = []
    scenes = []
    for contract, part in zip(topology.contracts, parts, strict=True):
        actions = []
        for action in part.actions:
            extra = patches.pop(action.id, [])
            label = [*action.label[:-1], *extra, action.label[-1]]
            actions.append(action.model_copy(update={"label": label}))
        start = 0
        for cid in contract.choice_points:
            cp = cp_plans[cid]
            stop = start + len(cp.candidates)
            candidates = part.choice_candidates[start:stop]
            start = stop
            members = {candidate.action for candidate in candidates}
            positions = [i for i, a in enumerate(actions) if a.id in members]
            if len(positions) != len(cp.candidates) or len(members) != len(positions):
                raise GateError(issues.E_CP_CANDIDATES, "候选与本场景行为不符", cid, part.scene)
            shuffled = [actions[i] for i in positions]
            Random(stable_hash(meta.seed, cid)).shuffle(shuffled)
            for position, member in zip(positions, shuffled, strict=True):
                actions[position] = member
            choices.append(
                ChoicePoint(
                    id=cid,
                    scene=part.scene,
                    stage=cp.stage,
                    infer_from=cp.infer_from,
                    candidates=candidates,
                    consume_flag=cp.consume_flag,
                )
            )
        if start != len(part.choice_candidates):
            raise GateError(issues.E_CP_CANDIDATES, "未绑定的候选", part.scene)
        scenes.append(
            DraftScene(
                id=part.scene,
                kind=contract.kind,
                act=contract.act,
                text=DraftSceneText(
                    first_visit=part.first_visit_variants, revisit=part.revisit_variants
                ),
                actions=actions,
            )
        )
    if patches or len(choices) != len(cp_plans) or {c.id for c in choices} != set(cp_plans):
        raise GateError(issues.E_REF_MISSING, "未绑定的标签补丁或抉择点", *patches)
    bindings = topology.bound_macro.entry_slot_bindings
    acts = [
        DraftAct(
            id=a.id,
            order=a.order,
            time=a.time,
            interface_vars=a.interface_vars,
            clock=ClockDef(ticks=[TickEntry(tick=t.tick, events=t.events) for t in a.ticks]),
            entry_scenes=[bindings[slot.slot_id] for slot in a.entry_slots],
            entry_offset=a.entry_offset,
            goal_seed=a.goal_seed,
        )
        for a in sorted(plan.acts, key=lambda act: act.order)
    ]
    events = {ev.id: ev for ev in topology.bound_macro.bound_global_events}
    if set(events) != {ev.id for ev in plan.global_events}:
        raise GateError(issues.E_REF_MISSING, "全局事件未完全绑定")
    draft = StructuralScenario(
        meta=meta,
        truth=truth,
        qualities=qualities,
        structure=DraftStructure(
            start_scene=acts[0].entry_scenes[0],
            acts=acts,
            progress_spines=plan.progress_spines,
            entry_hooks=plan.entry_hooks,
            archetype_data=InvestigationData(
                archetype="investigation", conclusions=plan.conclusions, choice_points=choices
            ),
        ),
        scenes=scenes,
        events=[
            *(events[e.id] for e in plan.global_events),
            *(ev for p in parts for ev in p.local_events),
        ],
        endings=bind_endings(plan, bindings, ids),
        overlays=overlay.scene_overlays,
        codex_entries=[DraftCodexPlan.model_validate(c.model_dump()) for c in plan.codex_plans],
    )
    return draft.model_copy(deep=True)
