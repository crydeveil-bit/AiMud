"""按单场景或全局范围请求渲染。逐调用校验文本位，禁止跨场补写。"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from aimud.compiler.common import GateError, envelope, invoke
from aimud.contracts.analysis import Analysis
from aimud.contracts.issues import E_RENDER_INCOMPLETE
from aimud.contracts.llm import LLMClient, LLMResponse
from aimud.contracts.pipeline import (
    G3Artifact,
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    _slots,
    assemble_scenario,
)
from aimud.contracts.scenario import Scenario


@dataclass(frozen=True)
class RenderJob:
    scope: str
    slots: tuple[tuple[str, int], ...]
    payload: dict[str, object]


def render_jobs(
    structural: LayerEnvelope[StructuralScenario],
    g3: LayerEnvelope[G3Artifact],
    analysis: Analysis,
    *,
    content_prefs: Sequence[str] = (),
) -> list[RenderJob]:
    sc = structural.content
    style = (Path(__file__).resolve().parents[3] / "docs/design/style-guide.md").read_text(
        encoding="utf-8"
    )
    contracts = {c.scene: c for c in g3.content.contracts}
    minimum = {(u.slot, u.variant_index): sorted(u.min_knowledge) for u in analysis.text_usage}
    owner = {s.id: s.id for s in sc.scenes}
    owner.update({a.id: s.id for s in sc.scenes for a in s.actions})
    owner.update({ov.id: ov.scene for ov in sc.overlays})
    local_events = {ev.id: "SC_" + ev.id[3:].split("__")[0] for ev in sc.events if "__" in ev.id}
    owner.update(local_events)
    expected = {
        key: (row.get("seed") or row.get("narration_seed"), limit)
        for key, row, limit in _slots(sc.model_dump(mode="json", by_alias=True))
    }
    jobs = []
    for scene in [*sc.scenes, None]:
        scope = scene.id if scene else "global"
        slots = [
            (slot, i) for slot, i in expected if owner.get(slot.split("/")[0], "global") == scope
        ]
        payload: dict[str, object] = {
            "scope": scope,
            "style_guide": style,
            "truth": sc.truth,
            "contract": contracts.get(scope),
            "scene": scene,
            "slots": [
                dict(
                    slot=s,
                    variant_index=i,
                    seed=expected[s, i][0],
                    limit=expected[s, i][1],
                    min_knowledge=minimum.get((s, i), []),
                )
                for s, i in slots
            ],
            "events": [e for e in sc.events if local_events.get(e.id, "global") == scope],
            "overlays": [o for o in sc.overlays if o.scene == scope],
            "knowledge": sc.qualities.knowledge,
            "endings": [] if scene else sc.endings,
            "codex": [] if scene else sc.codex_entries,
            "acts": [] if scene else sc.structure.acts,
        }
        if content_prefs:
            payload["content_prefs"] = list(content_prefs)
        jobs.append(RenderJob(scope, tuple(slots), payload))
    return jobs


def render_part(
    job: RenderJob, *, llm_client: LLMClient, run_id: str, feedback: str = ""
) -> LLMResponse[TextRenderBundle]:
    reply = invoke(
        TextRenderBundle,
        "G6",
        "mid",
        "render",
        job.payload,
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
    )
    part = reply.parsed
    if sorted(job.slots) != sorted((v.slot, v.variant_index) for v in part.variants) or (
        job.scope != "global" and (part.journals or part.codex or part.act_goals)
    ):
        raise GateError(E_RENDER_INCOMPLETE, "渲染结果与请求的范围不一致", job.scope)
    return reply


def render_bundle(
    structural: LayerEnvelope[StructuralScenario],
    g3: LayerEnvelope[G3Artifact],
    analysis: Analysis,
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
    content_prefs: Sequence[str] = (),
) -> LayerEnvelope[TextRenderBundle]:
    replies = [
        render_part(job, llm_client=llm_client, run_id=run_id, feedback=feedback)
        for job in render_jobs(structural, g3, analysis, content_prefs=content_prefs)
    ]
    reply = replies[-1]
    bundle = reply.parsed.model_copy(
        update={"variants": [v for r in replies for v in r.parsed.variants]}
    )
    assemble_scenario(structural.content, bundle)
    return envelope("G6", bundle, [structural.content_hash, g3.content_hash], reply)


def render_scenario(
    structural: LayerEnvelope[StructuralScenario],
    g3: LayerEnvelope[G3Artifact],
    analysis: Analysis,
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
    content_prefs: Sequence[str] = (),
) -> Scenario:
    rendered = render_bundle(
        structural,
        g3,
        analysis,
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
        content_prefs=content_prefs,
    )
    return assemble_scenario(structural.content, rendered.content)
