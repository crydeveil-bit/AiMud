"""真实前缀上共写笔记和候选。每片经本地代码门后交 M10 按计划顺序合并。"""

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Sequence
from itertools import islice

from pydantic_core import to_jsonable_python

from aimud.compiler.common import GateError, envelope
from aimud.compiler.g6_guidance import RenderJob, bind_terms, render_groups, render_jobs
from aimud.compiler.inscriptions import writing_view
from aimud.compiler.planner.criteria import has_details
from aimud.compiler.planner.evidence import covers_evidence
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
from aimud.text_gates.narrative import check_narrative

__all__ = [
    "RenderJob",
    "bind_terms",
    "check_part",
    "check_prefixes",
    "combine_parts",
    "global_refresh_job",
    "render_bundle",
    "render_groups",
    "render_jobs",
    "render_part",
    "render_scenario",
    "split_part",
]


def global_refresh_job(job: RenderJob, retained: TextRenderBundle) -> RenderJob:
    """只授权被上游修订影响的笔记和结局。多入口须带齐全部直接出处。"""
    ids = tuple(k for k in job.journal_ids if k not in retained.journals)
    held = {(v.slot, v.variant_index) for v in retained.variants}
    slots = tuple(k for k in job.slots if k not in held)
    if (
        job.scope != "global"
        or not (slots or ids)
        or any(not s.startswith("ED_") for s, _ in slots)
    ):
        raise ValueError("无效的全局补绘范围")
    data = job.payload
    fixed = [r for r in data["fixed_slots"] if r.get("knowledge") in ids]
    variants = [r for r in data["slots"] if (r["slot"], r["variant_index"]) in slots]
    allowed = {f for row in [*fixed, *variants] for f in row["allowed_facts"] or ()}
    endings = {s.partition("/")[0] for s, _ in slots}
    entrances = {k: rows for k, rows in data["entrances"].items() if k in endings}
    events = {r["event"] + "/text" for rows in entrances.values() for r in rows if "event" in r}
    events.update(
        r["slot"] for note in fixed for r in note["sources"] if r["slot"].startswith("EV_")
    )
    payload = {
        **data,
        "slots": variants,
        "fixed_slots": fixed,
        "knowledge": [k for k in data["knowledge"] if k.id in ids],
        "facts": {k: text for k, text in data["facts"].items() if k in allowed},
        "acts": [],
        "codex": [],
        "turns": [],
        "entrances": entrances,
        "retained_events": [v for v in retained.variants if v.slot in events],
    }
    if not slots:
        del payload["ending_only"]
    return RenderJob(job.scope, slots, payload, ids)


def _readable(text: str) -> str:
    return "".join(
        c
        for c in unicodedata.normalize("NFKC", text)
        if not c.isspace() and unicodedata.category(c) != "Cf"
    )


# RenderedVariant.slot 是自由字符串。只回显编号和已知路径，不能把模型正文带进反馈。
_SLOT = re.compile(
    r"(?:SC|AC|EV|ED|OV|KN|AT|CX)_[a-z0-9_]{1,61}"
    r"(?:/(?:first_visit|revisit|label|text|outcome/(?:success|failure|partial)/text"
    r"|journal|goal_text|title))?"
)


def _check_keys(
    job: RenderJob, part: TextRenderBundle, fixed_values: list[tuple[str, str]]
) -> None:
    problems = []
    expected = Counter(job.slots)
    actual = Counter((v.slot, v.variant_index) for v in part.variants)
    if missing := list(islice(expected - actual, 6)):
        problems.append(f"缺少 variants (slot, variant_index) {missing}")
    if extra := actual - expected:
        slots = [
            (slot if _SLOT.fullmatch(slot) else "非法槽名", i if i < 1_000_000 else "序号越界")
            for slot, i in islice(extra, 6)
        ]
        problems.append(
            f"多余或重复 variants (slot, variant_index) {slots}，"
            "只写 slots 中的每对一次，禁止回传 locked_terms.labels"
        )
    needed = Counter(row["slot"] for row in job.payload["fixed_slots"])
    counts = Counter(slot for slot, _ in fixed_values)
    if missing_fixed := list(islice(needed - counts, 6)):
        problems.append(f"缺少 fixed 项 {missing_fixed}，按 fixed_slots 补齐")
    if extra_fixed := list(islice(counts - needed, 6)):
        problems.append(
            f"多余或重复 fixed 项 {extra_fixed}，只写 fixed_slots，禁止回传 locked_terms.journals"
        )
        if not needed:
            problems.append("fixed_slots 为空时 journals={}、codex=[]、act_goals={}")
    if problems:
        raise GateError(issues.E_RENDER_INCOMPLETE, "；".join(problems), job.scope)


def _check_notes(cp: str, keys: list[str], part: TextRenderBundle) -> None:
    if len(keys) > 1 and len({_readable(part.journals[k]) for k in keys}) == 1:
        notes = [(f"{k}/journal", 0) for k in keys]
        raise GateError(
            issues.E_RENDER_INCOMPLETE,
            f"真实前缀中的笔记全部雷同 (slot, variant_index) {notes}",
            cp,
        )


def check_prefixes(jobs: Sequence[RenderJob], bundle: TextRenderBundle) -> None:
    """每条完整见证还可能读到其他分片的历史笔记，只能在合并或回放后校验。"""
    for job in jobs:
        for group in job.payload["candidate_groups"]:
            keys = group["prefix"]["journals"]
            if missing := [k for k in keys if k not in bundle.journals]:
                raise GateError(
                    issues.E_RENDER_INCOMPLETE, "完整前缀缺少笔记", group["id"], *missing
                )
            _check_notes(group["id"], keys, bundle)


def check_part(
    job: RenderJob, part: TextRenderBundle, *, align_groups: Collection[str] = ()
) -> None:
    """键集合、长度、许可词表与可辨认性先在最小重试范围内拦截。"""
    fixed = job.payload["fixed_slots"]
    fixed_values = [(f"{k}/journal", v) for k, v in part.journals.items()]
    fixed_values.extend((f"{k}/goal_text", v) for k, v in part.act_goals.items())
    for entry in part.codex:
        fixed_values.extend([(f"{entry.id}/title", entry.title), (f"{entry.id}/text", entry.text)])
    _check_keys(job, part, fixed_values)
    check_narrative(job.payload, part)
    texts = {(v.slot, v.variant_index): v.text for v in part.variants}
    texts.update({(slot, 0): text for slot, text in fixed_values})
    forbidden = [*job.payload["forbidden_terms"], *job.payload["content_prefs"]]
    for row in [*job.payload["slots"], *fixed]:
        key = row["slot"], row["variant_index"]
        text = texts[key]
        if not _readable(text):
            raise GateError(issues.E_TEXT_EMPTY, "正文不得为空", key[0], str(key[1]))
        if (length := text_length(text)) > row["limit"]:
            raise GateError(
                issues.E_TEXT_LENGTH,
                f"当前 {length} 字，长度上限 {row['limit']}",
                key[0],
                str(key[1]),
            )
        if "[DRAFT:" in text:
            raise GateError(issues.E_DRAFT_TEXT, "不得含占位符", key[0], str(key[1]))
        if any(t in text for t in forbidden if t.strip()):
            raise GateError(issues.E_STYLE_FORBIDDEN, "触犯画风或内容禁词", key[0], str(key[1]))
        if any(t in text for t in row["forbidden_terms"]):
            raise GateError(issues.E_SPOILER_TERM, "含未获准的剧透词", key[0], str(key[1]))
    lost = []
    for row in [*job.payload["slots"], *fixed]:
        rows = row.get("evidence_rows", [])
        quotes = [_readable(c) for c in row.get("criteria", ())]
        if not quotes and not rows:
            continue
        note = _readable(texts[row["slot"], row["variant_index"]])
        if (
            (
                "inscription" in row
                and texts[row["slot"], row["variant_index"]] != row["inscription"]
            )
            or (
                "recorded_before" in row
                and not texts[row["slot"], row["variant_index"]].startswith(row["recorded_before"])
            )
            or any(c not in note for c in quotes)
            or (quotes and not has_details(note, quotes))
            or (rows and not covers_evidence(note, rows, quotes))
        ):
            lost.append(row["slot"])
    if lost:
        raise GateError(
            issues.E_CP_UNINFERABLE,
            "须原样保留本槽 criteria，按 evidence_rows 逐行列全标的及属性，"
            "同属性标的可用顿号并列，摘要和授证结果也须独立覆盖",
            *lost,
        )
    for group in job.payload["candidate_groups"]:
        # 能确定性识别的错位：把另一行动专属的种子或候选值原样写到本行动。
        # 改写后的命题仍须经语义审校与正式盲测。
        owners: dict[str, set[str]] = {}
        for slot, value in group["values"].items():
            owners.setdefault(_readable(value), set()).add(slot)
        for row in job.payload["slots"]:
            if row["slot"] in group["values"]:
                owners.setdefault(_readable(row["seed"]), set()).add(row["slot"])
        targets: dict[str, str] = group.get("targets", {})
        # 具名证据的 S1 命题是行为契约。每个变体和单槽补丁都要核对，不能只靠同屏比较。
        locked = {
            (r["slot"], r["variant_index"]): _readable(r["seed"].rpartition(" ")[2])
            for r in job.payload["slots"]
            if r["slot"] in group["values"]
            and targets.get(r["slot"].removesuffix("/label")) == group["values"][r["slot"]]
            and any(f.get("criteria") or f.get("evidence_rows") for f in fixed)
        }
        frames: dict[tuple[str, int], tuple[str, str]] = {}
        for slot, index in job.slots:
            if slot not in group["values"]:
                continue
            label = _readable(texts[slot, index])
            if targets:
                subject = _readable(targets[slot.removesuffix("/label")])
                if (
                    label != locked.get((slot, index), label)
                    or label.count(subject) != 1
                    or any(
                        _readable(other) in label
                        for other in targets.values()
                        if _readable(other) != subject
                    )
                ):
                    raise GateError(
                        issues.E_CP_CANDIDATES,
                        "按 targets 仅写本行动的标的一次，具名命题照抄 seed 空格后的动作",
                        group["id"],
                        slot,
                        str(index),
                    )
                frames[slot, index] = label.partition(subject)[::2]
            binding = owners.get(label)
            if binding and slot not in binding:
                raise GateError(
                    issues.E_CP_CANDIDATES, "标签使用其他候选的原文", group["id"], slot, str(index)
                )
        for refs in group["screens"]:
            labels = [texts[key] for key in refs]
            normalized = Counter(_readable(s) for s in labels)
            if len(normalized) != len(labels):
                repeated = [key for key in refs if normalized[_readable(texts[key])] > 1]
                raise GateError(
                    issues.E_CP_CANDIDATES,
                    f"同屏候选不可区分 (slot, variant_index) {repeated}",
                    group["id"],
                )
            # 共写或整组去泄题时才要求只替换标的。单槽修补没有权限改写同屏其他行动。
            if targets and group["id"] in align_groups and len({frames[key] for key in refs}) > 1:
                raise GateError(
                    issues.E_CP_CANDIDATES,
                    "同屏使用相同句式，仅替换 targets 中的标的",
                    group["id"],
                )
            lengths = [text_length(s) for s in labels]
            if 10 * max(lengths) > 13 * min(lengths):
                sizes = [(*key, n) for key, n in zip(refs, lengths, strict=True)]
                raise GateError(
                    issues.E_CP_ASYMMETRIC,
                    f"同屏字数不对称 (slot, variant_index, 字数) {sizes}，最长须 ≤ 最短 × 1.3",
                    group["id"],
                )
        keys = [k for k in group["prefix"]["journals"] if k in part.journals]
        _check_notes(group["id"], keys, part)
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
                issues.E_INTERACTABLE_UNCOVERED,
                "请在 sampled=true 的标签补入实体名称或别名",
                job.scope,
                entity,
            )


def render_part(
    job: RenderJob, *, llm_client: LLMClient, run_id: str, feedback: str = ""
) -> LLMResponse[TextRenderBundle]:
    version, prompt = load_prompt("G6", "joint", 1) if job.joint else load_prompt("G6", "render", 2)
    payload = to_jsonable_python(job.payload, by_alias=True)
    recorded = writing_view(payload)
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
    prefixes = {
        (r["slot"], r["variant_index"]): r["recorded_before"]
        for r in payload["slots"]
        if "recorded_before" in r
    }
    if recorded or prefixes:
        variants = []
        for v in reply.parsed.variants:
            if prefix := prefixes.get((v.slot, v.variant_index)):
                if not _readable(v.text):
                    raise GateError(issues.E_TEXT_EMPTY, "补写结果不得为空", v.slot)
                v = v.model_copy(update={"text": prefix + v.text})
            variants.append(v)
        # 不覆盖模型重复回传的结果。保留冲突，由原键集合门禁拒绝。
        part = reply.parsed.model_copy(update={"variants": [*variants, *recorded]})
        reply = reply.model_copy(update={"parsed": part})
    check_part(job, reply.parsed, align_groups=[q["id"] for q in job.payload["candidate_groups"]])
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
    for group in render_groups(jobs):
        locked = combine_parts(parts)
        for job in group:
            reply = render_part(
                bind_terms(job, locked), llm_client=llm_client, run_id=run_id, feedback=feedback
            )
            parts.append(reply.parsed)
    bundle = combine_parts(parts)
    check_prefixes(jobs, bundle)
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
