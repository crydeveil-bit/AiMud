"""《换名环廊》真实 G5.5 行动映射和文本变异。只读归档，不重新生成模型回答。"""

from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.compiler.choice_targets import resolve_targets
from aimud.compiler.common import GateError, envelope
from aimud.compiler.g6_render import check_part, render_jobs, split_part
from aimud.compiler.planner.criteria import journal_criteria, journal_evidence
from aimud.compiler.planner.evidence import compact_row, covers_evidence, observation_evidence
from aimud.compiler.planner.intent import IntentError
from aimud.compiler.planner.lowering import materialize
from aimud.compiler.planner.semantic import Semantic
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.pipeline import (
    LayerEnvelope,
    StructuralScenario,
    content_digest,
    extract_text_bundle,
)
from aimud.contracts.scenario import FrozenScenario
from aimud.validator import validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v4-frozen"


def archive():
    (g1,) = LIVE.glob("G1-*.json")
    (g55,) = LIVE.glob("G5.5-*.json")
    story = LayerEnvelope[Semantic].model_validate_json(g1.read_bytes())
    assert content_digest(story.content) == story.content_hash
    return story.content.intent, LayerEnvelope[StructuralScenario].model_validate_json(
        g55.read_bytes()
    )


@pytest.fixture(scope="module")
def live():
    intent, draft = archive()
    sc = FrozenScenario.model_validate_json((LIVE / "frozen.json").read_bytes()).scenario
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), catalog)
    assert report.passed and graph is not None
    g3 = envelope("G5.5", materialize(draft.content).graph, [draft.content_hash])
    jobs = render_jobs(
        draft,
        g3,
        graph,
        catalog=catalog,
        choice_targets=resolve_targets(draft.content, intent),
        criteria=journal_criteria(intent, draft.content),
        evidence=journal_evidence(intent, draft.content),
    )
    return sc, jobs


def test_nonordinal_names_and_operation_bound_by_action_even_for_partial_repairs(live):
    sc, jobs = live
    for cp in sc.structure.archetype_data.choice_points:
        job = next(j for j in jobs if any(g["id"] == cp.id for g in j.payload["candidate_groups"]))
        group = next(g for g in job.payload["candidate_groups"] if g["id"] == cp.id)
        assert group["targets"] == {c.action: c.value for c in cp.candidates}
        part = split_part(job, extract_text_bundle(sc))
        check_part(job, part)
        wrong = [c.action + "/label" for c in cp.candidates if not c.is_correct]
        i, j = [next(i for i, v in enumerate(part.variants) if v.slot == s) for s in wrong]
        a, b = part.variants[i], part.variants[j]
        part.variants[i] = a.model_copy(update={"text": b.text})
        part.variants[j] = b.model_copy(update={"text": a.text})
        for aligned in ((), [cp.id]):
            with pytest.raises(GateError, match=issues.E_CP_CANDIDATES):
                check_part(job, part, align_groups=aligned)
        part.variants[j] = b
        part.variants[i] = a.model_copy(update={"text": "不" + a.text})
        with pytest.raises(GateError, match=issues.E_CP_CANDIDATES):
            check_part(job, part)


@pytest.mark.parametrize(
    ("knowledge", "mutation"),
    [
        ("KN_seam", "底缝留有双线X"),
        ("KN_seam", "底缝留有双线，三只口袋都有缝。"),
        ("KN_seam", "底缝留有双线。灰袋底缝双线，蓝袋底缝单线。"),
        ("KN_seam", "底缝留有双线。灰袋、蓝袋底缝双线，白袋底缝单线。"),
        ("KN_seam", "底缝留有双线。灰袋、白袋底缝双线，蓝袋底缝并非单线。"),
        ("KN_seam", "底缝留有双线。灰袋、白袋底缝双线，蓝袋底缝单线。白袋底缝单线。"),
        ("KN_index", "左孔保持起毛。底缝留有双线。灰袋、白袋底缝双线，蓝袋底缝单线。"),
        ("KN_mirror", "青片、黄片镜背缺口朝上，棕片镜背缺口朝下。"),
    ],
)
def test_original_and_summary_must_each_cover_all_rows(live, knowledge, mutation):
    sc, jobs = live
    job = next(j for j in jobs if knowledge in j.journal_ids)
    part = split_part(job, extract_text_bundle(sc))
    check_part(job, part)
    part.journals[knowledge] = mutation
    with pytest.raises(GateError, match=issues.E_CP_UNINFERABLE) as error:
        check_part(job, part)
    assert error.value.issues[0].refs == [knowledge + "/journal"]


@pytest.mark.parametrize("edit", ["reason_prefix", "claim_prefix", "claim_suffix"])
def test_legacy_bag_evidence_survives_incidental_prose(live, edit):
    intent, draft = archive()
    expected = journal_evidence(intent, draft.content)
    original = next(q for q in intent.questions if q.id == "CP_bag")
    observations = []
    for row in original.observations:
        if edit == "reason_prefix":
            blue = row.cells["蓝袋"]
            changed = blue.model_copy(update={"reason": "因为" + blue.reason})
            row = row.model_copy(update={"cells": {**row.cells, "蓝袋": changed}})
        else:
            prose = "近处有灰尘。"
            claim = prose + row.claim if edit == "claim_prefix" else row.claim + prose
            row = row.model_copy(update={"claim": claim})
        observations.append(row)
    bag = original.model_copy(update={"observations": tuple(observations)})
    questions = tuple(bag if q.id == bag.id else q for q in intent.questions)
    edited = intent.model_copy(update={"questions": questions})
    actual = journal_evidence(edited, draft.content)
    for k in ("KN_seam", "KN_holes", "KN_index"):
        assert actual.get(k) == expected[k]
    assert len(actual["KN_index"]) == 2

    sc, jobs = live
    job = next(j for j in jobs if "KN_seam" in j.journal_ids)
    slots = {r["knowledge"]: r for r in job.payload["fixed_slots"] if "knowledge" in r}
    assert slots["KN_seam"]["evidence_rows"] == actual["KN_seam"]
    part = split_part(job, extract_text_bundle(sc))
    check_part(job, part)
    for short in ("底缝留有双线XX", "底缝留有双线。XY"):
        part.journals["KN_seam"] = short
        with pytest.raises(GateError, match=issues.E_CP_UNINFERABLE) as error:
            check_part(job, part)
        assert error.value.issues[0].refs == ["KN_seam/journal"]


def test_every_direct_grant_including_summary_event_uses_the_same_evidence(live):
    sc, jobs = live
    checked = set()
    for job in jobs:
        required = {
            (r["slot"], r["variant_index"]): r["evidence_rows"]
            for r in job.payload["slots"]
            if r.get("evidence_rows")
        }
        if not required:
            continue
        part = split_part(job, extract_text_bundle(sc))
        for i, v in enumerate(part.variants):
            if rows := required.get((v.slot, v.variant_index)):
                text = "。".join(map(compact_row, rows)) + "。"
                part.variants[i] = v.model_copy(update={"text": text})
        check_part(job, part)
        for i, v in enumerate(part.variants):
            if (v.slot, v.variant_index) not in required:
                continue
            part.variants[i] = v.model_copy(update={"text": "只留下一道印。"})
            with pytest.raises(GateError, match=issues.E_CP_UNINFERABLE) as error:
                check_part(job, part)
            assert v.slot in error.value.issues[0].refs
            part.variants[i] = v
            checked.add(v.slot)
    assert "EV_index/text" in checked
    assert any(name.startswith("AC_") for name in checked)


@pytest.mark.parametrize(
    ("detail", "covered"),
    [
        ("同为右袖磨白", True),
        ("非右袖磨白", False),
        ("同为非右袖磨白", False),
        ("同为右袖口磨白", False),
        ("右袖处磨白", False),
        ("同为都是右袖磨白", False),
    ],
)
def test_affirmative_connector_preserves_exact_evidence(detail, covered):
    rows = [{"素边片": "右袖磨白", "青边片": "右袖磨白", "褐边片": "左袖磨白"}]
    assert (
        covers_evidence(
            f"留样右袖磨白。 素边片、青边片{detail}， 褐边片左袖磨白。",
            rows,
            ["留样右袖磨白"],
        )
        is covered
    )


def test_affirmative_connector_preserves_unique_abbreviation():
    rows = [{"灰袋": "底缝双线", "白袋": "底缝双线", "蓝袋": "底缝单线"}]
    assert covers_evidence("底缝双线。灰袋、白袋均为双线，蓝袋单线。", rows, ["底缝双线"])
    assert not covers_evidence(
        "底缝双线。灰袋、白袋均为底缝留有双线X，蓝袋单线。", rows, ["底缝双线"]
    )


def test_s1_explicit_detail_is_bound_to_observation_fact_reason_and_polarity():
    intent, draft = archive()
    row = intent.questions[0].observations[1]
    fact = next(f.statement for f in draft.content.truth.facts if f.id == "FC_seam")
    for name, cell in row.cells.items():
        row.cells[name] = cell.model_copy(
            update={"detail": cell.reason.split("，")[0][len(name) :]}
        )
    valid = observation_evidence(row, [fact], True)
    assert covers_evidence("灰袋和白袋底缝双线，蓝袋底缝单线。", [valid])
    assert not covers_evidence("灰袋和蓝袋底缝双线，白袋底缝单线。", [valid])
    with pytest.raises(IntentError, match=issues.E_CP_UNINFERABLE):
        observation_evidence(row, [fact.replace("蓝袋底缝单线", "蓝袋底缝双线")], True)
    original = row.cells["灰袋"]
    for change in (dict(detail=None), dict(reason="看起来差不多。"), dict(detail="底缝单线")):
        row.cells["灰袋"] = original.model_copy(update=change)
        with pytest.raises(IntentError, match=issues.E_CP_UNINFERABLE):
            observation_evidence(row, [fact], True)
    row.cells["灰袋"] = original.model_copy(update={"relation": "contradiction"})
    with pytest.raises(IntentError, match=issues.E_FACT_CONFLICT):
        observation_evidence(row, [fact], True)


def test_no_silent_fallback_for_malformed_named_targets_or_banned_name():
    intent, draft = archive()
    with pytest.raises(IntentError, match=issues.E_CP_CANDIDATES):
        resolve_targets(draft.content, intent, ["灰袋"])
    q = intent.questions[0]
    candidates = list(q.candidates)
    candidates[1] = candidates[1].model_copy(update={"proposition": "交回蓝袋"})
    changed = q.model_copy(update={"candidates": tuple(candidates)})
    with pytest.raises(IntentError, match=issues.E_CP_CANDIDATES):
        resolve_targets(
            draft.content, intent.model_copy(update={"questions": (changed, *intent.questions[1:])})
        )
