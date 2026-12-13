"""G5 跨场景生成条件标签与叠加段，保留 G4 原始内容。"""

from collections.abc import Sequence

from aimud.compiler.common import GateError, envelope, invoke
from aimud.compiler.g4_scene import SceneScope
from aimud.contracts import issues
from aimud.contracts.ids import local_scene_slug, scene_slug
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import (
    G3Artifact,
    LayerEnvelope,
    MacroPlan,
    OverlayArtifact,
    SceneExpansion,
)


def generate_overlay(
    macro: LayerEnvelope[MacroPlan],
    g3: LayerEnvelope[G3Artifact],
    expansions: Sequence[LayerEnvelope[SceneExpansion]],
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
) -> LayerEnvelope[OverlayArtifact]:
    """按场景声明顺序归并并行产出的 G4 摘要与父哈希。"""
    contracts = g3.content.contracts
    scenes = {e.content.scene: e for e in expansions}
    if len(scenes) != len(expansions) or set(scenes) != {c.scene for c in contracts}:
        raise GateError(issues.E_STRUCTURE, "G4 展开须与场景合同一一对应")
    scopes = {}
    owners: dict[str, str] = {}
    summaries = []
    parents = [macro.content_hash, g3.content_hash]
    for contract in contracts:
        row = scenes[contract.scene]
        parents.append(row.content_hash)
        expansion = row.content
        scopes[contract.scene] = SceneScope(expansion, contract, macro.content, g3.content)
        for action in expansion.actions:
            if action.id in owners:
                raise GateError(issues.E_ID_DUP, "行为编号重复", action.id)
            owners[action.id] = contract.scene
        summaries.append(
            {
                "scene": contract.scene,
                "act": contract.act,
                "summary": contract.summary,
                "tone_beat": contract.tone_beat,
                "local_qualities": expansion.local_qualities,
                "actions": [
                    {"id": a.id, "label": a.label, "visible_when": a.visible_when}
                    for a in expansion.actions
                ],
            }
        )
    payload = {
        "scenes": summaries,
        "global_qualities": macro.content.global_qualities,
        "acts": macro.content.acts,
    }
    reply = invoke(
        OverlayArtifact,
        "G5",
        "mid",
        "overlay",
        payload,
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
    )
    for patch in reply.parsed.label_variants:
        if patch.action not in owners:
            raise GateError(issues.E_REF_MISSING, "标签行为不存在", patch.action)
        for variant in patch.variants:
            scopes[owners[patch.action]].condition(variant.when)
    seen = set()
    for overlay in reply.parsed.scene_overlays:
        if overlay.id in seen:
            raise GateError(issues.E_ID_DUP, "叠加段编号重复", overlay.id)
        seen.add(overlay.id)
        if overlay.scene not in scopes:
            raise GateError(issues.E_REF_MISSING, "叠加场景不存在", overlay.id, overlay.scene)
        slug = local_scene_slug(overlay.id)
        if slug is not None and slug != scene_slug(overlay.scene):
            expected = scene_slug(overlay.scene)
            raise GateError(
                issues.E_LOCAL_SCOPE,
                f"局部编号必须使用本场景前缀 {expected}__"
                f"（原样保留 SC_ 后的下划线，例如 OV_{expected}__xxx）",
                overlay.id, overlay.scene,
            )
        scopes[overlay.scene].condition(overlay.when)
    return envelope("G5", reply.parsed, parents, reply)
