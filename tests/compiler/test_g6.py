"""联合共写的本地门、唯一所有权、术语读取和 M3 基线同回合字数预算。"""

import json
from copy import deepcopy
from dataclasses import replace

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
    with pytest.raises(GateError, match=code) as caught:
        render_part(job, llm_client=FakeLLMClient([data]), run_id="offline")
    slot, index = job.slots[0]
    assert slot in str(caught.value) and str(index) in str(caught.value)
    if code == issues.E_CP_ASYMMETRIC:
        assert "variant_index" in str(caught.value)
    else:
        assert caught.value.issues[0].refs == [slot, str(index)]


@pytest.mark.parametrize("position", [1, -1], ids=["scene", "global"])
def test_reject_locked_journal_by_id(case, position):
    jobs = case[-1]
    job = jobs[position]
    if job.scope == "global":
        job = replace(job, payload={**job.payload, "known_journals": ["KN_mark"]})
    job = bind_terms(job, out(jobs[0]))
    data = render(to_jsonable_python(job.payload))
    data["journals"].update(job.payload["locked_terms"]["journals"])
    client = FakeLLMClient([data])
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE) as caught:
        render_part(job, llm_client=client, run_id="offline")
    message = caught.value.issues[0].message
    assert "KN_mark/journal" in message and "locked_terms.journals" in message
    assert data["journals"]["KN_mark"] not in message
    assert ("journals={}" in message) == (position == 1)
    assert len(client.calls) == 1 and client.calls[0].schema is TextRenderBundle


def test_extra_locked_duplicate_and_untrusted_slots(case):
    jobs = case[-1]
    scene = bind_terms(jobs[2], out(jobs[0]))
    part = out(scene)
    locked = scene.payload["locked_terms"]["labels"][0]
    missing = part.variants.pop()
    duplicate = part.variants[0]
    unsafe = locked.model_copy(update={"slot": "AC_a__b/label\n敏感指令", "text": "敏感正文"})
    part.variants.extend([duplicate, locked, unsafe])
    part.journals["KN_mark"] = "敏感笔记"
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE) as caught:
        check_part(scene, part)
    message = caught.value.issues[0].message
    for v in [missing, duplicate, locked]:
        assert str((v.slot, v.variant_index)) in message
    assert "locked_terms.labels" in message and "KN_mark/journal" in message
    assert "非法槽名" in message and "敏感" not in message and locked.text not in message


def test_extra_diagnostics_limit_each_list_to_six_distinct_keys(case):
    job = case[-1][1]
    part = out(job)
    for i in range(7):
        extra = part.variants[0].model_copy(update={"slot": f"EV_extra{i}/text"})
        part.variants.extend([extra, extra])
        part.journals[f"KN_extra{i}"] = "不应出现在诊断中"
    with pytest.raises(GateError) as caught:
        check_part(job, part)
    message = caught.value.issues[0].message
    assert "EV_extra5/text" in message and "KN_extra5/journal" in message
    assert "extra6" not in message and "不应出现在诊断中" not in message


def test_repeated_prefix_notes_identify_journals(case):
    job = case[-1][0]
    part = out(job)
    payload = deepcopy(job.payload)
    row = next(r for r in payload["fixed_slots"] if r["knowledge"] == "KN_mark")
    payload["fixed_slots"].append({**row, "slot": "KN_copy/journal", "knowledge": "KN_copy"})
    payload["candidate_groups"][0]["prefix"]["journals"] = ["KN_mark", "KN_copy"]
    part.journals["KN_copy"] = part.journals["KN_mark"]
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE) as caught:
        check_part(replace(job, payload=payload), part)
    assert "KN_copy/journal" in str(caught.value) and "KN_mark/journal" in str(caught.value)
    assert part.journals["KN_copy"] not in str(caught.value)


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
        with pytest.raises(GateError, match=issues.E_CP_CANDIDATES) as caught:
            check_part(job, TextRenderBundle.model_validate(data))
        assert a["slot"] in str(caught.value)
        if mode == "swap":
            assert caught.value.issues[0].refs[-2:] == [a["slot"], str(a["variant_index"])]
        else:
            assert b["slot"] in str(caught.value) and "查看柜门" not in str(caught.value)
    part = out(job)
    part.act_goals["AT_hall"] = "越权"
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE):
        check_part(job, part)
    global_job = case[-1][-1]
    global_part = out(global_job)
    global_part.codex.append(global_part.codex[0])
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE) as caught:
        check_part(global_job, global_part)
    assert global_part.codex[0].id + "/title" in str(caught.value)
    assert global_part.codex[0].id + "/text" in str(caught.value)


def test_entity_in_locked_candidates_must_be_sampled(case):
    jobs = case[-1]
    scene = bind_terms(jobs[2], out(jobs[0]))
    scene = replace(scene, payload={**scene.payload, "interactables": {"EN_stamp": ["北柜"]}})
    check_part(scene, out(scene))
    unobserved = replace(scene, payload={**scene.payload, "sampled_labels": []})
    with pytest.raises(GateError, match=issues.E_INTERACTABLE_UNCOVERED) as caught:
        check_part(unobserved, out(scene))
    assert "EN_stamp" in str(caught.value) and "北柜" not in str(caught.value)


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


def test_fixed_journal_ids_in_joint_and_global_payloads(case):
    original, graph, _, _ = case
    data = original.content.model_copy(deep=True)
    data.qualities.knowledge.append(
        data.qualities.knowledge[0].model_copy(update={"id": "KN_extra"})
    )
    draft = original.model_copy(update={"content": data, "content_hash": content_digest(data)})
    analysis = analyzed(materialize_structural_preview(data))
    jobs = render_jobs(draft, graph, analysis, catalog=CATALOG)
    for job, expected in [(jobs[0], "KN_mark"), (jobs[-1], "KN_extra")]:
        output = render(to_jsonable_python(job.payload))
        client = FakeLLMClient([output])
        reply = render_part(job, llm_client=client, run_id="offline")
        payload = json.loads(client.calls[0].user_prompt)
        rows = payload["fixed_slots"]
        keys = [row["knowledge"] for row in rows if row["slot"].endswith("/journal")]
        assert keys == [expected] == list(reply.parsed.journals)
        assert all(
            row["slot"] == row["knowledge"] + "/journal" for row in rows if "knowledge" in row
        )


@pytest.mark.parametrize(
    ("layer", "name", "version"), [("G6", "joint", 1), ("G6", "render", 2), ("M8", "patch", 2)]
)
def test_prompt_examples_are_valid_and_use_raw_knowledge_ids(layer, name, version):
    from pydantic import ValidationError

    from aimud.contracts.patch import PatchSet, SetJournal
    from aimud.llm import load_prompt

    _, prompt = load_prompt(layer, name, version)
    examples = [json.loads(line) for line in prompt.splitlines() if line.startswith("{")]
    assert "禁止" in prompt and "/journal 后缀" in prompt
    if layer == "M8":
        patches = [PatchSet.model_validate(example) for example in examples]
        notes = [op for p in patches for op in p.ops if isinstance(op, SetJournal)]
        assert notes and all("/" not in op.knowledge for op in notes)
        return
    bundles = [TextRenderBundle.model_validate(example) for example in examples]
    assert any(b.journals for b in bundles)
    if name == "joint":
        assert all(b.variants and b.journals and not b.codex and not b.act_goals for b in bundles)
    else:
        assert any(b.act_goals and b.codex for b in bundles)
    for bundle in bundles:
        for key in bundle.journals:
            assert "/" not in key and key.startswith("KN_")
            bad = bundle.model_dump()
            bad["journals"][key + "/journal"] = bad["journals"].pop(key)
            with pytest.raises(ValidationError):
                TextRenderBundle.model_validate(bad)
