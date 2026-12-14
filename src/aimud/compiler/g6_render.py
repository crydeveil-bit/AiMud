"""真实前缀上共写笔记和候选。每片经本地代码门后交 M10 按计划顺序合并。"""

import json
import unicodedata
from collections import Counter
from collections.abc import Sequence

from pydantic_core import to_jsonable_python

from aimud.compiler.common import GateError, envelope
from aimud.compiler.g6_guidance import RenderJob, bind_terms, render_jobs
from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.llm import LLMClient, LLMResponse
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import (
    G3Artifact,
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.text import text_length
from aimud.llm import load_prompt

__all__ = [
    "RenderJob",
    "bind_terms",
    "check_part",
    "combine_parts",
    "render_bundle",
    "render_jobs",
    "render_part",
    "render_scenario",
    "split_part",
]


def _readable(text: str) -> str:
    return "".join(
        c
        for c in unicodedata.normalize("NFKC", text)
        if not c.isspace() and unicodedata.category(c) != "Cf"
    )


def check_part(job: RenderJob, part: TextRenderBundle) -> None:
    """键集合、长度、许可词表与可辨认性先在最小重试范围内拦截。"""
    expected = Counter(job.slots)
    actual = Counter((v.slot, v.variant_index) for v in part.variants)
    if expected != actual:
        missing = list((expected - actual).elements())[:6]
        extra = sum((actual - expected).values())
        raise GateError(
            issues.E_RENDER_INCOMPLETE, f"variants 缺少 {missing}，重复或多余 {extra} 项", job.scope
        )
    fixed = job.payload["fixed_slots"]
    fixed_values = [(f"{k}/journal", v) for k, v in part.journals.items()]
    fixed_values.extend((f"{k}/goal_text", v) for k, v in part.act_goals.items())
    for entry in part.codex:
        fixed_values.extend([(f"{entry.id}/title", entry.title), (f"{entry.id}/text", entry.text)])
    counts = Counter(slot for slot, _ in fixed_values)
    needed = Counter(row["slot"] for row in fixed)
    if counts != needed:
        missing_fixed = [slot for slot in needed if not counts[slot]]
        extra = sum((counts - needed).values())
        raise GateError(
            issues.E_RENDER_INCOMPLETE,
            f"固定文本缺少 {missing_fixed[:6]}，重复或多余 {extra} 项",
            job.scope,
        )
    texts = {(v.slot, v.variant_index): v.text for v in part.variants}
    texts.update({(slot, 0): text for slot, text in fixed_values})
    forbidden = [*job.payload["forbidden_terms"], *job.payload["content_prefs"]]
    for row in [*job.payload["slots"], *fixed]:
        key = row["slot"], row["variant_index"]
        text = texts[key]
        if not _readable(text):
            raise GateError(issues.E_TEXT_EMPTY, "正文不得为空", key[0], str(key[1]))
        if text_length(text) > row["limit"]:
            raise GateError(issues.E_TEXT_LENGTH, f"长度上限 {row['limit']}", key[0], str(key[1]))
        if "[DRAFT:" in text:
            raise GateError(issues.E_DRAFT_TEXT, "不得含占位符", key[0], str(key[1]))
        if any(t in text for t in forbidden if t.strip()):
            raise GateError(issues.E_STYLE_FORBIDDEN, "触犯画风或内容禁词", key[0], str(key[1]))
        if any(t in text for t in row["forbidden_terms"]):
            raise GateError(issues.E_SPOILER_TERM, "含未获准的剧透词", key[0], str(key[1]))
    for group in job.payload["candidate_groups"]:
        # 能确定性识别的错位：把另一行动专属的种子或候选值原样写到本行动。
        # 改写后的命题仍须经语义审校与正式盲测。
        owners: dict[str, set[str]] = {}
        for slot, value in group["values"].items():
            owners.setdefault(_readable(value), set()).add(slot)
        for row in job.payload["slots"]:
            if row["slot"] in group["values"]:
                owners.setdefault(_readable(row["seed"]), set()).add(row["slot"])
        for slot, index in job.slots:
            if slot not in group["values"]:
                continue
            binding = owners.get(_readable(texts[slot, index]))
            if binding and slot not in binding:
                raise GateError(issues.E_CP_CANDIDATES, "标签使用其他候选的原文", group["id"], slot)
        for refs in group["screens"]:
            labels = [texts[key] for key in refs]
            if len({_readable(s) for s in labels}) != len(labels):
                raise GateError(issues.E_CP_CANDIDATES, "同屏候选不可区分", group["id"])
            lengths = [text_length(s) for s in labels]
            if 10 * max(lengths) > 13 * min(lengths):
                raise GateError(issues.E_CP_ASYMMETRIC, f"同屏字数不对称 {lengths}", group["id"])
        keys = group["prefix"]["journals"]
        if len(keys) > 1 and len({_readable(part.journals[k]) for k in keys}) == 1:
            raise GateError(issues.E_RENDER_INCOMPLETE, "真实前缀中的笔记全部雷同", group["id"])
    sampled = set(job.payload.get("sampled_labels", []))
    labels = [texts[key] for key in job.slots if key in sampled]
    labels.extend(
        v.text
        for v in job.payload.get("locked_terms", {}).get("labels", [])
        if (v.slot, v.variant_index) in sampled
    )
    for entity, names in job.payload.get("interactables", {}).items():
        if not any(name.strip() and name in label for name in names for label in labels):
            raise GateError(
                issues.E_INTERACTABLE_UNCOVERED, "标签缺少实体名称或别名", job.scope, entity
            )


def render_part(
    job: RenderJob, *, llm_client: LLMClient, run_id: str, feedback: str = ""
) -> LLMResponse[TextRenderBundle]:
    version, prompt = load_prompt("G6", "joint", 1) if job.joint else load_prompt("G6", "render", 2)
    payload = to_jsonable_python(job.payload, by_alias=True)
    if feedback:
        payload["feedback"] = feedback
    reply = llm_client.generate_structured(
        TextRenderBundle,
        layer="G6",
        tier="mid",
        system_prompt=prompt,
        prompt_version=version,
        user_prompt=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        run_id=run_id,
    )
    check_part(job, reply.parsed)
    return reply


def combine_parts(parts: Sequence[TextRenderBundle]) -> TextRenderBundle:
    """拒绝所有重复所有权，含会被字典合并静默覆盖的笔记、幕目标。"""
    variants = [v for part in parts for v in part.variants]
    codex = [c for part in parts for c in part.codex]
    journals = {k: v for part in parts for k, v in part.journals.items()}
    goals = {k: v for part in parts for k, v in part.act_goals.items()}
    if (
        len({(v.slot, v.variant_index) for v in variants}) != len(variants)
        or len({c.id for c in codex}) != len(codex)
        or len(journals) != sum(len(p.journals) for p in parts)
        or len(goals) != sum(len(p.act_goals) for p in parts)
    ):
        raise GateError(issues.E_RENDER_INCOMPLETE, "重复分片所有权")
    return TextRenderBundle(variants=variants, journals=journals, codex=codex, act_goals=goals)


def split_part(job: RenderJob, bundle: TextRenderBundle) -> TextRenderBundle:
    """T 级修复后按原始分片归属再拆回，不能把候选归给场景或把笔记全归给 global。"""
    slots = set(job.slots)
    return TextRenderBundle(
        variants=[v for v in bundle.variants if (v.slot, v.variant_index) in slots],
        journals={k: bundle.journals[k] for k in job.journal_ids},
        codex=bundle.codex if job.scope == "global" else [],
        act_goals=bundle.act_goals if job.scope == "global" else {},
    )


def render_bundle(
    structural: LayerEnvelope[StructuralScenario],
    g3: LayerEnvelope[G3Artifact],
    analysis: Analysis,
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
    content_prefs: Sequence[str] = (),
    catalog: Catalog | None = None,
) -> LayerEnvelope[TextRenderBundle]:
    jobs = render_jobs(structural, g3, analysis, content_prefs=content_prefs, catalog=catalog)
    parts: list[TextRenderBundle] = []
    for joint in (True, False):
        locked = combine_parts(parts)
        for job in jobs:
            if job.joint == joint:
                reply = render_part(
                    bind_terms(job, locked), llm_client=llm_client, run_id=run_id, feedback=feedback
                )
                parts.append(reply.parsed)
    bundle = combine_parts(parts)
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
    catalog: Catalog | None = None,
) -> Scenario:
    rendered = render_bundle(
        structural,
        g3,
        analysis,
        llm_client=llm_client,
        run_id=run_id,
        feedback=feedback,
        content_prefs=content_prefs,
        catalog=catalog,
    )
    return assemble_scenario(structural.content, rendered.content)
