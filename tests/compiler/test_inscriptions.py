"""《回印楼的空相》三组题、实盘拒稿、场景和索引事件在同一张 M2 图上复核。"""

import json
from copy import deepcopy

import pytest
from pydantic_core import to_jsonable_python

from aimud.compiler.choice_targets import resolve_targets
from aimud.compiler.common import GateError, envelope
from aimud.compiler.g6_render import bind_terms, check_part, combine_parts, render_jobs, render_part
from aimud.compiler.inscriptions import question_text, writing_view
from aimud.compiler.planner.criteria import journal_criteria, journal_evidence
from aimud.compiler.planner.evidence import covers_evidence
from aimud.compiler.planner.lowering import materialize
from aimud.compiler.planner.semantic import Semantic
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.pipeline import (
    LayerEnvelope,
    StructuralScenario,
    content_digest,
    materialize_structural_preview,
)
from aimud.llm import FakeLLMClient
from aimud.validator import InvestigationPlugin, validate
from planner.test_table_story import CAT, LIVE


@pytest.fixture(scope="module")
def jobs():
    s1 = LayerEnvelope[Semantic].model_validate_json((LIVE / "G1-314ac0353f60.json").read_bytes())
    draft = LayerEnvelope[StructuralScenario].model_validate_json(
        (LIVE / "G5.5-f4a02861e040.json").read_bytes()
    )
    intent = s1.content.intent
    sc = materialize_structural_preview(draft.content)
    report, graph = validate(
        sc,
        MEDIUM_SCALE,
        release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION),
        InvestigationPlugin(MEDIUM_SCALE),
        CAT,
    )
    assert report.passed and graph.state_count == 30580
    batches = render_jobs(
        draft,
        envelope("G5.5", materialize(draft.content).graph, [draft.content_hash]),
        graph,
        catalog=CAT,
        choice_targets=resolve_targets(draft.content, intent),
        criteria=journal_criteria(intent, draft.content),
        evidence=journal_evidence(intent, draft.content),
    )
    locked = combine_parts([question_text(job.payload) for job in batches if job.joint])
    return {j.scope: bind_terms(j, locked) for j in batches}


def test_all_nine_evidence_rejections_eliminated_at_the_source(jobs):
    samples = json.loads((LIVE / "rejected-samples.json").read_bytes())
    rejected = [
        s
        for s in samples
        if s["gate"].startswith("G6/") and s["codes"] == [issues.E_CP_UNINFERABLE]
    ]
    assert len(rejected) == 9
    for sample in rejected:
        job = jobs[sample["gate"].split("/")[1]]
        if job.joint:
            part = question_text(job.payload)
            check_part(job, part, align_groups=["CP_role"])
            assert part.journals["KN_duties"].endswith("木牌封门独签，瓷牌、铜牌守灯连签。")
        else:
            view = to_jsonable_python(job.payload)
            fixed = writing_view(view)
            assert set(sample["issues"][0]["refs"]) <= {v.slot for v in fixed}
            assert all("袖口磨白" not in v.text for v in fixed)
    assert sum(j.joint for j in jobs.values()) == 3
    for job in jobs.values():
        if job.joint:
            part = question_text(job.payload)
            check_part(job, part, align_groups=[g["id"] for g in job.payload["candidate_groups"]])
            partial = deepcopy(job.payload)
            del partial["fixed_slots"][0]["evidence_rows"]
            assert question_text(partial) is None


def test_author_scope_and_permissions_across_all_scenes(jobs):
    fixed = set()
    mixed = set()
    for job in jobs.values():
        before = content_digest(job.payload)
        view = to_jsonable_python(job.payload)
        locked = writing_view(view)
        writable = {(r["slot"], r["variant_index"]) for r in view["slots"]}
        keys = {(v.slot, v.variant_index) for v in locked}
        assert not keys & writable and keys | writable == set(job.slots)
        assert before == content_digest(job.payload)
        fixed.update(v.slot for v in locked)
        original = {(r["slot"], r["variant_index"]): r for r in job.payload["slots"]}
        for r in view["slots"]:
            rule = original[r["slot"], r["variant_index"]]
            if "forbidden_group" in r:
                assert view["forbidden_groups"][r["forbidden_group"]] == rule["forbidden_terms"]
            if "recorded_before" in r:
                mixed.add(r["slot"])
                assert r["limit"] + len(r["recorded_before"]) == rule["limit"]
                assert "evidence_rows" not in r
    assert len(fixed) == 48 and "EV_index/text" in fixed
    assert len(mixed) == 7 and "AC_passage__unlock/outcome/success/text" in mixed


def _text(job, *, duplicate=False, suffix=""):
    def respond(req):
        data = json.loads(req.user_prompt)
        assert req.prompt_version == "G6/render.v2"
        assert '"answer"' not in req.user_prompt and '"relation"' not in req.user_prompt
        variants = []
        for r in data["slots"]:
            text = r.get("place", "") + r.get("landmark", "") + "纸页轻响。"
            if r.get("destination"):
                text = "核对后前往" + r["destination"] + "。"
            if r.get("wait"):
                text = "等待一刻。"
            if r.get("recorded_before"):
                text += suffix
            variants.append(dict(slot=r["slot"], variant_index=r["variant_index"], text=text))
        if duplicate:
            variants.append(data["recorded_results"][0])
        return dict(variants=variants, journals={}, act_goals={})

    return render_part(job, llm_client=FakeLLMClient(respond), run_id="record").parsed


def test_full_and_partial_inscriptions_cannot_be_forged_or_overwritten(jobs):
    job = jobs["SC_supply"]
    part = _text(job)
    with pytest.raises(GateError, match=issues.E_RENDER_INCOMPLETE):
        _text(job, duplicate=True)
    with pytest.raises(GateError, match=issues.E_CP_UNINFERABLE):
        _text(job, suffix="留样右孔起毛。")
    edits = 0
    for i, v in enumerate(part.variants):
        if "留样" not in v.text:
            continue
        for text in [v.text.replace("留样", "假样"), v.text.replace("灰袋", "白袋"), v.text[:1]]:
            other = part.model_copy(deep=True)
            other.variants[i] = v.model_copy(update={"text": text})
            with pytest.raises(GateError):
                check_part(job, other)
        edits += 1
    assert edits == 4


@pytest.mark.parametrize(
    "change",
    [
        "灰袋与左孔起毛",
        "灰袋、左孔起毛",
        "灰袋同为非左孔起毛",
        "灰袋左孔起毛，以上均为伪造",
        "灰袋左孔起毛，实际上并非如此",
    ],
)
def test_group_connector_requires_a_real_subject_and_no_retraction(change):
    assert not covers_evidence(
        change + "，蓝袋左孔起毛，白袋右孔起毛。",
        [{"灰袋": "左孔起毛", "蓝袋": "左孔起毛", "白袋": "右孔起毛"}],
    )
