"""联合共写的本地门、唯一所有权、术语读取和 M3 基线同回合字数预算。"""

import json

import pytest
from pydantic_core import to_jsonable_python

from aimud.compiler import GateError, merge_structural
from aimud.compiler.g6_budget import overlong_turns, turn_budget
from aimud.compiler.g6_render import (
    bind_terms,
    check_part,
    combine_parts,
    render_jobs,
    render_part,
    split_part,
)
from aimud.contracts import issues
from aimud.contracts.pipeline import (
    TextRenderBundle,
    assemble_scenario,
    content_digest,
    materialize_structural_preview,
    strip_texts,
)
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.text_gates.witness import build_witnesses

from .sample import CATALOG, SPEC, render
from .test_flow import analyzed, layers


@pytest.fixture(scope="module")
def case():
    card, truth, macro, graph, scenes, overlay = layers()
    draft = merge_structural(SPEC, card, truth, macro, graph, scenes, overlay)
    preview = materialize_structural_preview(draft.content)
    analysis = analyzed(preview)
    jobs = render_jobs(draft, graph, analysis, content_prefs=["禁用母题"], catalog=CATALOG)
    return draft, graph, analysis, jobs


def out(job):
    return TextRenderBundle.model_validate(render(to_jsonable_python(job.payload)))


def test_joint_screens_and_ownership(case):
    draft, graph, analysis, jobs = case
    preview = materialize_structural_preview(draft.content)
    witnesses = build_witnesses(preview, build_index(preview), analysis)
    first = jobs[0]
    assert first.joint and not any(job.joint for job in jobs[1:])
    assert first.journal_ids == ("KN_mark",)
    assert first.payload["support_sets"] == {"CN_stamp": [["KN_mark"]]}
    raw = json.dumps(to_jsonable_python(first.payload), ensure_ascii=False)
    assert all(term not in raw for term in ('"truth"', '"is_correct"', "只有东柜收活人的信。"))
    for question, cp in zip(
        first.payload["candidate_groups"],
        preview.structure.archetype_data.choice_points,
        strict=True,
    ):
        witness = witnesses[cp.id]
        assert question["id"] == cp.id
        assert question["prefix"] == {
            "actions": witness.actions,
            "journals": witness.knowledge_ids,
            "labels": dict(zip(witness.action_ids, witness.label_indices, strict=True)),
            "path_hash": witness.path_hash,
        }
        assert question["values"] == {c.action + "/label": c.value for c in cp.candidates}
        assert len(question["screens"]) == 1
        screen = question["screens"][0]
        assert [s for s, _ in screen] != list(question["values"])
        assert set(screen) == {(k, 0) for k in question["values"]}
    parts = [out(job) for job in jobs]
    whole = combine_parts(parts)
    assert [split_part(job, whole) for job in jobs] == parts
    assert strip_texts(assemble_scenario(draft.content, whole)) == draft.content
    # 即使某分片重复的只有 dict 键、且值相同，也不能静默合并。
    for part in (parts[0], parts[-1]):
        duplicate = part.model_copy(update={"variants": []})
        with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE):
            combine_parts([whole, duplicate])
    assert all(content_digest(job.payload) for job in jobs)
    assert graph.content.contracts[0].scene == jobs[1].scope


def test_bind_only_terms_permitted_by_real_samples_and_contract(case):
    draft, graph, analysis, jobs = case
    locked = out(jobs[0])
    first = bind_terms(jobs[1], locked)
    assert first.payload["locked_terms"] == {"labels": [], "journals": locked.journals}
    assert "locked_terms" not in jobs[1].payload
    scene = bind_terms(jobs[2], locked)
    assert scene.payload["locked_terms"]["journals"] == {}
    assert len(scene.payload["locked_terms"]["labels"]) == 3
    assert all(v.slot.startswith("AC_a0_n1__") for v in scene.payload["locked_terms"]["labels"])
    assert scene.payload["facts"] == {}
    graph2 = graph.content.model_copy(deep=True)
    graph2.contracts[0].must_not_reveal.append("FC_mark")
    updated = graph.model_copy(update={"content": graph2, "content_hash": content_digest(graph2)})
    limited = bind_terms(render_jobs(draft, updated, analysis)[1], locked)
    assert limited.payload["locked_terms"]["journals"] == {}
    assert limited.payload["facts"] == {}
    assert all("正印" in row["forbidden_terms"] for row in limited.payload["slots"])
    assert any(
        row.get("narration_seed") == "纸响" and row["repeat"] == "repeatable"
        for row in limited.payload["slots"]
    )


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", issues.E_TEXT_EMPTY),
        (" \n\u200b", issues.E_TEXT_EMPTY),
        ("签" * 25, issues.E_TEXT_LENGTH),
        ("签", issues.E_CP_ASYMMETRIC),
        ("[DRAFT:候选]", issues.E_DRAFT_TEXT),
        ("正印入柜", issues.E_SPOILER_TERM),
        ("试验！", issues.E_STYLE_FORBIDDEN),
        ("禁用母题", issues.E_STYLE_FORBIDDEN),
    ],
)
def test_per_part_rejections(case, text, code):
    job = case[-1][0]
    data = render(to_jsonable_python(job.payload))
    data["variants"][0]["text"] = text
    with pytest.raises(GateError, match=code):
        render_part(job, llm_client=FakeLLMClient([data]), run_id="offline")


def test_per_part_wrong_identity_or_duplicate(case):
    job = case[-1][0]
    for mode in ("swap", "invisible", "duplicate"):
        data = render(to_jsonable_python(job.payload))
        a, b = data["variants"][:2]
        if mode == "swap":
            a["text"], b["text"] = b["text"], a["text"]
        if mode == "invisible":
            a["text"], b["text"] = "查看柜门", "查\u200b看柜门"
        if mode == "duplicate":
            a["text"], b["text"] = "查看柜门", "查看柜门"
        with pytest.raises(GateError, match=issues.E_CP_CANDIDATES):
            check_part(job, TextRenderBundle.model_validate(data))
    part = out(job)
    part.act_goals["AT_hall"] = "越权"
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE):
        check_part(job, part)
    global_job = case[-1][-1]
    global_part = out(global_job)
    global_part.codex.append(global_part.codex[0])
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE):
        check_part(global_job, global_part)


def test_entity_in_locked_candidates_must_be_sampled(case):
    from dataclasses import replace

    jobs = case[-1]
    scene = bind_terms(jobs[2], out(jobs[0]))
    scene = replace(scene, payload={**scene.payload, "interactables": {"EN_stamp": ["北柜"]}})
    check_part(scene, out(scene))
    unobserved = replace(scene, payload={**scene.payload, "sampled_labels": []})
    with pytest.raises(GateError, match=issues.E_INTERACTABLE_UNCOVERED):
        check_part(unobserved, out(scene))


def test_budget_tracks_actual_render_turn_combinations(case):
    draft, _, analysis, jobs = case
    preview = materialize_structural_preview(draft.content)
    plan = turn_budget(preview, analysis, catalog=CATALOG)
    assert plan.limit == 350 and all(
        sum(plan.targets[k] for k in refs) <= 350 for refs in plan.counts
    )
    parts = [out(job) for job in jobs]
    assert overlong_turns(assemble_scenario(draft.content, combine_parts(parts)), analysis) == []
    refs = (
        ("AC_a0_n0__walk0/outcome/success/text", 0),
        ("EV_t1/text", 0),
        ("SC_a0_n1/first_visit", 0),
    )
    assert plan.counts[refs] == 500
    for job, part in zip(jobs, parts, strict=True):
        table = {(r["slot"], r["variant_index"]): r for r in job.payload["slots"]}
        for i, variant in enumerate(part.variants):
            key = variant.slot, variant.variant_index
            if key in refs:
                row = table[key]
                assert row["budget"] == plan.targets[key] < row["limit"]
                part.variants[i] = variant.model_copy(update={"text": "云" * row["limit"]})
        check_part(job, part)
    rows = overlong_turns(assemble_scenario(draft.content, combine_parts(parts)), analysis)
    assert rows[0]["count"] == 500 and rows[0]["chars"] == 440
    assert [(s["slot"], s["variant_index"]) for s in rows[0]["slots"]] == list(refs)
